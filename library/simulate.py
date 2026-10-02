"""THE RUN LOOP (2026-09-30, step 1 of the engine core). A strategy is run over one name the only way the engine allows:

  - the clock moves from one decision instant to the next (a strategy's own: by default each session's close; any instant it names, a
    15:50 decision for a sale at the close included);
  - between two instants the matcher fills the orders resting on the book from the candles of that stretch alone (matcher.advance);
  - at an instant the strategy is called with the DOOR at that moment and a copy of its book: it reads prices only through the door
    (a read past now raises LookAhead) and answers with orders to place and whether to cancel the ones resting;
  - an order is live from the instant it is placed; a market-on-close whose cutoff has passed, a market-on-open whose open has passed,
    raise IllegalOrder;
  - AN UNCLEAR MINUTE (one that cannot say what came first) follows the `unclear` setting: 'stopped', the
    default, takes the outcome in which the stop fired; 'held' the other, only to measure how much the assumption matters; 'halt' stops
    the run. The fills it decides are labelled assumed and every choice is recorded in the result;
  - THE MARKET CANNOT BE TOLD (a day or part of a day that needs its minutes and has none; an order shape two paths do not bound; the
    'halt' setting): the run STOPS there and says why - nothing after that instant is reported.

  causal_run  the run on the full data and on the data cut at an instant must agree on everything up to that instant.
  until       the book carried past the last decision to an instant (the matcher alone, no decision): a weekly strategy's book as it
              stands at a Wednesday's close - its Monday open filled, nothing placed since. The paper book's model reads it (books.alpha).

Run: python simulate.py"""
import copy as _copy
import sys
from dataclasses import dataclass, field

import matcher as M
import exchange_time as XT
import timeline as TL


@dataclass
class Decision:
    place: tuple = ()               # orders to place (matcher.Order; attached orders as matcher.Child in .children)
    cancel: object = False          # True: cancel every resting order first; a collection of order ids: cancel those
    state: object = None            # the strategy's own memory, carried to its next decision


class Strategy:
    """Decides at its instants from what the door shows, its book and its own state; never reads prices any other way."""

    def times(self, cal, date):
        return [cal.close(date)]

    def initial_state(self):
        return None

    def decide(self, door, book, state):
        return Decision(state=state)


@dataclass
class Result:
    name: str
    fills: list = field(default_factory=list)       # every fill; a fill an unclear minute decided carries "assumed": the setting's value
    assumed: list = field(default_factory=list)     # every unclear minute: when, the choice, the fills chosen and those passed over
    halted: dict = None                             # {"at", "why"}: the run stopped there; nothing after `at` is reported
    book: M.Book = None
    decisions: int = 0
    settled: dict = field(default_factory=dict)     # session parts settled by the daily candle ("by_day") and walked in minutes ("by_minutes")


def _place(book, od, T, cal):
    od = _copy.copy(od)
    if od.kind in ("STP", "LMT") and od.level is None:
        raise TL.IllegalOrder("a %s %s without a level" % (od.side, od.kind))
    if od.kind == "TRAIL":                                       # IBKR's: a distance, and a reference price (or its first line) to start from
        if od.pct is None or (od.peak is None and od.level is None):
            raise TL.IllegalOrder("a trailing %s without its distance and its reference price" % od.side)
        if od.peak is None:
            od.peak = od.level / (1 - od.pct) if od.side == "SELL" else od.level / (1 + od.pct)
        od.level = M.line(od.side, od.pct, od.floor, od.peak)
    if od.kind == "MOO":
        if od.session is None:
            od.session = cal.dates[cal.first_open_after(T)]
        elif cal.open(od.session) <= T:
            raise TL.IllegalOrder("a market-on-open for %s placed at %s, after that open" % (od.session, XT.wall(T)))
    elif od.kind == "MOC":
        if od.session is None:
            od.session = cal.dates[cal.first_cutoff_at_or_after(T)]
        elif cal.moc_cutoff(od.session) < T:
            raise TL.IllegalOrder("a market-on-close for %s placed at %s, after its cutoff %s" % (od.session, XT.wall(T), XT.wall(cal.moc_cutoff(od.session))))
    elif od.tif == "DAY" and od.session is None:
        k = cal.session_at(T)
        od.session = cal.dates[k if k is not None else cal.first_open_after(T)]
    book.seq += 1
    od.id = book.seq
    od.placed = T
    od.parent = None
    book.orders.append(od)


def run(strategy, name, source, cal=None, start=None, end=None, mode="auto", unclear="stopped", until=None):
    """The strategy over one name, decision instant by decision instant (see the module head); with `until`, the book carried from the
    last decision to that instant by the matcher alone (no decision in between - the data must reach it). Returns a Result."""
    cal = cal or XT.Calendar.xnys()
    days = {r["date"]: r for r in source.daily(name)}
    sessions = [d for d in source.sessions(name) if (start is None or d >= start) and (end is None or d <= end)]
    hz = source.horizon()
    instants = sorted({t for d in sessions for t in strategy.times(cal, d) if hz is None or t <= hz})   # the schedule: the sessions the name trades in, never past the data
    res = Result(name)
    book = M.Book()
    state = _copy.deepcopy(strategy.initial_state())
    if instants:
        clock = TL.Clock(instants[0])
        door = TL.Door(clock, source, cal)
        prev = None
        for T in instants:
            if prev is not None:
                try:
                    book, assumed = M.advance(book, name, prev, T, source, cal, days, mode, unclear, stats=res.settled)
                except M.Halt as ex:
                    res.halted = {"at": prev, "why": str(ex)}
                    break
                res.assumed += assumed
            clock.advance(T)
            try:
                d = strategy.decide(door, book.clone(), _copy.deepcopy(state))
            except TL.NoData as ex:
                res.halted = {"at": T, "why": str(ex)}
                break
            if d.cancel is True:
                book.orders = []
            elif d.cancel:
                gone = set(d.cancel)
                book.orders = [od for od in book.orders if od.id not in gone]
            for od in d.place:
                _place(book, od, T, cal)
            state = d.state
            res.decisions += 1
            prev = T
        if until is not None and res.halted is None and until > prev:
            try:
                book, assumed = M.advance(book, name, prev, until, source, cal, days, mode, unclear, stats=res.settled)
                res.assumed += assumed
            except M.Halt as ex:
                res.halted = {"at": prev, "why": str(ex)}
    res.book = book
    res.fills = book.fills
    return res


def causal_run(strategy, name, source, cut, cal=None, **kw):
    """The run on the full data and on the data as it stood at `cut`: every fill that ended by `cut` must be the same in both (price,
    side, quantity, time, reason, whether assumed). Returns (the number of fills compared, the first disagreement or None)."""
    cal = cal or XT.Calendar.xnys()
    full = run(strategy, name, source, cal, **kw)
    part = run(strategy, name, TL.Truncated(source, cal, cut), cal, **kw)
    key = lambda r: [(f["t"], f["t_end"], f["side"], f["qty"], round(f["price"], 9), f["why"], f.get("assumed")) for f in r.fills if f["t_end"] <= cut]
    a, b = key(full), key(part)
    if a == b:
        return len(a), None
    k = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return len(a), {"index": k, "full": a[k] if k < len(a) else None, "cut": b[k] if k < len(b) else None, "n": (len(a), len(b))}


class _Breakout(Strategy):
    """A rig strategy: flat - a buy stop at the last five days' high with a stop below the fill and one at the five days' low attached;
    held - a stop trailing the close, and after six sessions a sale at the next close."""

    def __init__(self, name, look=5, stop=0.01, hold=6):
        self.name, self.look, self.stop, self.hold = name, look, stop, hold

    def initial_state(self):
        return 0

    def decide(self, door, book, state):
        v = door.candles(self.name, "1D")
        if len(v) < self.look:
            return Decision(state=0)
        hi = max(r["h"] for r in v[-self.look:])
        lo = min(r["l"] for r in v[-self.look:])
        if book.pos == 0:
            return Decision(place=(M.Order("BUY", "STP", hi, why="break", children=(M.Child("SELL", "STP", pct=self.stop, why="stop"), M.Child("SELL", "STP", level=lo, why="floor"))),),
                            cancel=True, state=0)
        held = state + 1
        if held >= self.hold:
            return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="time"),), cancel=True, state=held)
        trail = max(book.avg * (1 - self.stop), v[-1]["c"] * (1 - 2 * self.stop))
        return Decision(place=(M.Order("SELL", "STP", trail, qty=book.pos, why="trail", oca="x"),), cancel=True, state=held)


def _tape(cal, first, n, seed, gaps=False, step=0.0012):
    import random
    rng = random.Random(seed)
    k0 = cal.index(first)
    daily, mins, px = [], {}, 100.0
    for d in cal.dates[k0:k0 + n]:
        dy, mm = TL._synth_day(cal, d, px, rng, step=step, gaps=gaps)
        daily.append(dy)
        mins[("T", d)] = mm
        px = dy["c"] * (1 + rng.gauss(0, 0.004))                   # an overnight move: the next day opens elsewhere
    return daily, mins


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    def raises(fn, exc):
        try:
            fn()
        except exc as ex:
            return str(ex)
        return None

    cal = XT.Calendar.xnys()
    daily, mins = _tape(cal, "2024-01-02", 60, 5)
    src = TL.TapeSource({"T": daily}, mins)
    dates = [r["date"] for r in daily]

    class LeakToday(Strategy):
        def times(self, cal, date):
            return [XT.et(date, "11:00")]

        def decide(self, door, book, state):
            door.candles("T", "1D").at(XT.wall(door.now())[:10])
            return Decision()

    class LeakMinute(LeakToday):
        def decide(self, door, book, state):
            door.candles("T", "1m", day=XT.wall(door.now())[:10])[91]
            return Decision()

    class LeakTomorrow(Strategy):
        def decide(self, door, book, state):
            today = XT.wall(door.now())[:10]
            door.candles("T", "1D").at(cal.dates[cal.index(today) + 1])
            return Decision()

    chk("ILLEGAL in a run: a strategy reading today's daily candle at 11:00 stops the run with LookAhead", raises(lambda: run(LeakToday(), "T", src, cal), TL.LookAhead) is not None)
    chk("ILLEGAL in a run: a strategy reading the 11:01 minute at 11:00 stops the run with LookAhead", raises(lambda: run(LeakMinute(), "T", src, cal), TL.LookAhead) is not None)
    chk("ILLEGAL in a run: a strategy reading tomorrow's candle at today's close stops the run with LookAhead", raises(lambda: run(LeakTomorrow(), "T", src, cal), TL.LookAhead) is not None)

    class CloseToday(Strategy):
        def decide(self, door, book, state):
            today = XT.wall(door.now())[:10]
            return Decision(place=(M.Order("BUY", "MOC", session=today),))

    msg = raises(lambda: run(CloseToday(), "T", src, cal), TL.IllegalOrder)
    chk("ILLEGAL: a buy at today's close decided at today's close is refused - its cutoff passed at 15:50", msg is not None and "15:50" in msg, str(msg))

    class CloseAt1550(Strategy):
        def times(self, cal, date):
            return [cal.close(date) - XT.MOC_CUTOFF, cal.close(date)]

        def decide(self, door, book, state):
            now = door.now()
            today = XT.wall(now)[:10]
            if today == dates[3] and XT.wall(now)[-5:] == "15:50" and book.pos == 0:
                return Decision(place=(M.Order("BUY", "MOC", session=today, why="at the close"),), state=state)
            return Decision(state=state)

    r5 = run(CloseAt1550(), "T", src, cal)
    chk("a buy at the close decided at 15:50 on the price known then is legal and fills at that day's closing auction",
        [(f["session"], f["price"], f["res"]) for f in r5.fills] == [(dates[3], daily[3]["c"], "close")] and r5.halted is None, str(r5.fills[:1]))
    key = lambda r: [(f["session"], f["side"], round(f["price"], 9), f["why"], f.get("assumed")) for f in r.fills]
    same = 0; n_f = 0; n_a = 0; first_bad = None
    for seed in (5, 6, 7, 8):
        dly, mns = _tape(cal, "2024-01-02", 60, seed, gaps=True)
        s_ = TL.TapeSource({"T": dly}, mns)
        for stop in (0.004, 0.01):
            a_ = run(_Breakout("T", stop=stop), "T", s_, cal, mode="auto")
            t_ = run(_Breakout("T", stop=stop), "T", s_, cal, mode="ticks")
            ok_ = key(a_) == key(t_) and [x["t"] for x in a_.assumed] == [x["t"] for x in t_.assumed] and a_.halted is None and t_.halted is None
            same += ok_; n_f += len(a_.fills); n_a += len(a_.assumed)
            if not ok_ and first_bad is None:
                first_bad = (seed, stop, next(((x, y) for x, y in zip(key(a_), key(t_)) if x != y), None))
    chk("EVENT TO EVENT == EVERY MINUTE: the same strategy decided by the day where the day can tell and opened into minutes where it cannot gives exactly the fills and the assumptions of a walk through every minute (8 runs over minutes that jump between each other, %d fills, %d unclear minutes)" % (n_f, n_a),
        same == 8 and n_f >= 60, str(first_bad))
    ra = run(_Breakout("T"), "T", src, cal)
    by = {r["date"]: r for r in daily}
    inside = all(by[f["session"]]["l"] - 1e-9 <= f["price"] <= by[f["session"]]["h"] + 1e-9 for f in ra.fills)
    at_open = all(abs(f["price"] - by[f["session"]]["o"]) < 1e-9 for f in ra.fills if f["at_open"])
    chk("every fill lies inside its day's range; every fill at an open is that day's open", inside and at_open)
    at_level = [f for f in ra.fills if not f["at_open"] and f["res"] != "close"]
    nd, nm = ra.settled.get("by_day", 0), ra.settled.get("by_minutes", 0)
    chk("every fill at a level inside a day is priced from that day's minutes, never from its daily candle (%d fills); the days no order reached were settled by their candle (%d days by the candle, %d walked in minutes)" % (len(at_level), nd, nm),
        len(at_level) > 5 and all(f["res"] == "1m" for f in at_level) and nd > 0 and nm > 0)
    found = None
    for seed in range(5, 80):
        dly, mns = _tape(cal, "2024-01-02", 60, seed, gaps=True)
        rn = run(_Breakout("T", stop=0.03), "T", TL.TapeSource({"T": dly}, {}), cal)
        rm = run(_Breakout("T", stop=0.03), "T", TL.TapeSource({"T": dly}, mns), cal)
        halt_day = rn.halted and rn.halted["why"].split(":")[0].split()[-1]
        before = lambda r: [(f["session"], f["side"], round(f["price"], 9), f["why"]) for f in r.fills if halt_day and f["session"] < halt_day]
        if rn.halted and len(before(rn)) >= 1:
            found = (seed, rn, rm, halt_day, before(rn) == before(rm), len(before(rn)))
            break
    chk("NO DATA, NO RESULT: without minutes the run stops at the first day that needs them and names it (%s); every fill before that day is the run with minutes' own (%s fills, tape %s)" % (found and found[1].halted["why"], found and found[5], found and found[0]),
        found is not None and "no minute data" in found[1].halted["why"] and found[4] and all(f["session"] <= found[3] for f in found[1].fills))
    # THE SETTING IN A RUN: a buy stop at 100 whose attached stop sits at the buy price, bought in a minute whose low is below 100 and close above it
    D = cal.dates[cal.index("2024-03-04"):cal.index("2024-03-04") + 6]
    flat = lambda d, p: {"date": d, "o": p, "h": p, "l": p, "c": p}
    dd = [flat(D[0], 99.0), None, flat(D[2], 101.0), flat(D[3], 101.0), None, flat(D[5], 102.0)]
    op1 = cal.open(D[1])
    m1 = [{"t": op1, "o": 99.0, "h": 99.5, "l": 99.0, "c": 99.8}, {"t": op1 + 1, "o": 99.8, "h": 100.5, "l": 99.7, "c": 100.2}, {"t": op1 + 2, "o": 100.2, "h": 101.0, "l": 100.1, "c": 101.0}]
    dd[1] = {"date": D[1], "o": 99.0, "h": 101.0, "l": 99.0, "c": 101.0}
    op4 = cal.open(D[4])
    m4 = [{"t": op4, "o": 101.0, "h": 101.5, "l": 100.8, "c": 101.2}, {"t": op4 + 1, "o": 101.2, "h": 102.0, "l": 101.1, "c": 102.0}]
    dd[4] = {"date": D[4], "o": 101.0, "h": 102.0, "l": 100.8, "c": 102.0}
    src2 = TL.TapeSource({"T": dd}, {("T", D[1]): m1, ("T", D[4]): m4})

    class Floor(Strategy):
        def initial_state(self):
            return 0

        def decide(self, door, book, state):
            k = state + 1
            if k == 1:
                return Decision(place=(M.Order("BUY", "STP", 100.0, why="entry", children=(M.Child("SELL", "STP", pct=0.0, why="floor"),)),), cancel=True, state=k)
            if k == 2 and book.pos > 0:
                return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="out"),), cancel=True, state=k)
            if k == 4:
                return Decision(place=(M.Order("BUY", "MOO", why="again"),), cancel=True, state=k)
            if k == 5 and book.pos > 0:
                return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="done"),), cancel=True, state=k)
            return Decision(cancel=True, state=k)

    rs, rh = run(Floor(), "T", src2, cal), run(Floor(), "T", src2, cal, unclear="held")
    rx = run(Floor(), "T", src2, cal, unclear="halt")
    fk = lambda r: [(f["session"], f["side"], f["price"], f["why"], f.get("assumed")) for f in r.fills]
    chk("THE SETTING 'stopped' in a run: the buy's minute cannot say whether its own-price stop fired - taken as fired (sold at 100 that minute, labelled assumed, recorded once); the next trade is untouched",
        fk(rs) == [(D[1], "BUY", 100.0, "entry", None), (D[1], "SELL", 100.0, "floor", "stopped"), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rs.assumed) == 1 and rs.halted is None, str(fk(rs)))
    chk("THE SETTING 'held' in a run: the same minute taken as held - sold at the next close 101 instead; the choice recorded",
        fk(rh) == [(D[1], "BUY", 100.0, "entry", None), (D[2], "SELL", 101.0, "out", None), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rh.assumed) == 1, str(fk(rh)))
    chk("THE SETTING 'halt' in a run: the run stops at that minute, names it, and reports nothing after", rx.halted is not None and "09:31" in rx.halted["why"] and all(f["session"] < D[1] for f in rx.fills), str(rx.halted))
    # UNTIL (2026-10-02, the paper book's model): a weekly strategy's book carried to a mid-week close by the matcher alone
    class _Weekly(Strategy):
        def times(self, cal_, date):
            return [cal_.close(date)] if cal_.period_last(date, "1W") == date else []

        def decide(self, door, book, state):
            if book.pos == 0:
                return Decision(place=(M.Order("BUY", "MOO", why="in"),), cancel=True)
            return Decision(place=(M.Order("SELL", "MOO", qty=book.pos, why="out"),), cancel=True)

    wk = [d for d in dates if cal.period_last(d, "1W") == d]
    mids = [d for d in dates[dates.index(wk[2]) + 1:] if cal.period_last(d, "1W") != d][:12]
    full = run(_Weekly(), "T", src, cal)
    ok_u = []
    for d in mids:
        X = cal.close(d)
        ru = run(_Weekly(), "T", TL.Truncated(src, cal, X), cal, until=X)
        rn = run(_Weekly(), "T", TL.Truncated(src, cal, X), cal)
        mine = [(f["session"], f["side"], f["price"], f["why"]) for f in ru.fills]
        truth = [(f["session"], f["side"], f["price"], f["why"]) for f in full.fills if f["t_end"] <= X]
        pos = sum(f["qty"] if f["side"] == "BUY" else -f["qty"] for f in full.fills if f["t_end"] <= X)
        ok_u.append(mine == truth and abs(ru.book.pos - pos) < 1e-9 and not ru.book.orders and ru.halted is None
                    and len(rn.fills) < len(ru.fills) and len(rn.book.orders) == 1 and rn.book.orders[0].kind == "MOO")
    chk("UNTIL: a weekly strategy's book carried to %d mid-week closes holds what the full run held then (its fills to that close, the same prices), nothing resting; without until the Monday market-on-open still rests unfilled" % len(mids),
        len(mids) == 12 and all(ok_u), str(ok_u))
    cuts = [cal.close(d) for d in (dates[12], dates[25], dates[40], dates[55])]
    bad = [causal_run(_Breakout("T"), "T", src, c, cal) for c in cuts]
    chk("CAUSAL: the run on the full data and on the data as it stood at four closes agree on every fill up to each close (%s fills compared)" % [n for n, _b in bad],
        all(b is None for _n, b in bad) and all(n > 0 for n, _b in bad), str([b for _n, b in bad if b][:1]))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
