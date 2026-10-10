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
  run_many    the same loop over many names, one matcher book each: a strategy that chooses among stocks or holds several (2026-10-03,
              engine step 5 - the Strategy pane's Net-flow follow first).

Run: python simulate.py"""
import copy as _copy
import sys
from dataclasses import dataclass, field

import numpy as np

import matcher as M
import exchange_time as XT
import timeline as TL


@dataclass
class Decision:
    place: tuple = ()               # orders to place (matcher.Order; attached orders as matcher.Child in .children)
    cancel: object = False          # True: cancel every resting order first; a collection of order ids: cancel those
    state: object = None            # the strategy's own memory, carried to its next decision


class Strategy:
    """Decides at its moments from what the door shows, its book and its own state; never reads prices any other way. `size`: the candles
    it decides on; `before_close`: it decides a minute before their close is set (its execution acts at the close) instead of at their
    end; `since`: the trading day (ISO date) its candles are read from (None: the series' first) - the run loop works the moments out
    (execution.decision_time), one rule at every size."""
    size = None
    before_close = False
    since = None

    def reads(self, names):
        """The series the strategy decides from (default: the names it trades) - the run decides only once every one exists (Source.born)."""
        return list(names)

    def decision_sizes(self):
        """The candle sizes whose ends it decides at (default: its own) - a rule reading several decides at each one's."""
        return [self.size]

    def initial_state(self):
        return None

    def decide(self, door, book, state):
        return Decision(state=state)


@dataclass
class Result:
    name: str
    fills: list = field(default_factory=list)       # every fill; a fill an unclear candle decided carries "assumed": the setting's value
    assumed: list = field(default_factory=list)     # every unclear candle: when, the choice, the fills chosen and those passed over
    halted: dict = None                             # {"at", "why"}: the run stopped there; nothing after `at` is reported
    book: M.Book = None
    decisions: int = 0
    settled: dict = field(default_factory=dict)     # the matcher's count: session stretches settled by a coarser candle ("coarse"), walked at the finest prices ("finest")


def since_moment(cal, since):
    """A strategy's `since` (an ISO date, None) as the moment its candles are read from: the start of that trading day."""
    return None if since is None else XT.stretch(cal, since, None)[0]


def _moments(strategy, names, door, source, cal, start=None, end=None):
    """THE SCHEDULE (one rule at every size, 2026-10-11): for each series the strategy decides from (Strategy.reads - the names it trades,
    or a basket's line), every candle of each size it decides at whose trading day lies in [start, end] - decided at its end once the data
    reaches it (the door's own rule: candles.reduce's ok - up to the first the data does not reach), or a minute before its close is set
    (execution.decision_time) where the data reaches that moment - after the candle began, from the moment every series it reads exists
    (Source.born). The candles are the door's own (one build for the schedule and the strategy's reading). The session under way (the
    trading day of the source's latest moment) is read only when a decision could fall inside it - its feed costs a call per name."""
    import execution as E
    bs = [b for b in (source.born(n) for n in strategy.reads(names)) if b is not None]
    b0 = max(bs) if bs else None
    sizes = strategy.decision_sizes()
    latest = source.latest()
    bound = np.iinfo(np.int64).max if latest is None else latest
    if latest is not None:
        pre = XT.day_parts(cal)[0]
        under = int(pre[int(np.searchsorted(pre, latest, side="right")) - 1])   # the session under way begins
        if not any(under < E.decision_time(cal, e, strategy.before_close) <= latest for sz in sizes for _s, e in XT.spans(cal, under, latest, sz, TL.SESSION)):
            bound = under
    out = set()
    for n in strategy.reads(names):                               # the series it decides from: their candles' ends are its moments
        for sz in sizes:
            s_ = door.series(n, sz, since_moment(cal, strategy.since))
            s_.extend(bound)
            for s, e, ok, k in zip(s_.cols["start"].tolist(), s_.cols["end"].tolist(), s_.cols["ok"].tolist(), s_.days_end().tolist()):
                t = E.decision_time(cal, e, strategy.before_close)
                if t > bound:
                    break
                if t >= e and not ok:
                    break                                         # the data does not reach this candle: the door knows none from here
                d = cal.dates[k]
                if (start is not None and d < start) or (end is not None and d > end):
                    continue
                if t <= s or (b0 is not None and t < b0):
                    continue
                if t < e and s_.seen(k) < t:
                    continue                                      # a decision inside the candle: the data must reach that moment
                out.add(t)
    return sorted(out)


def run(strategy, name, source, cal=None, start=None, end=None, mode="auto", unclear="stopped", until=None):
    """The strategy over one name, decision moment by decision moment (see the module head); with `until`, the book carried from the
    last decision to that moment by the matcher alone (no decision in between - the data must reach it). Returns a Result."""
    cal = cal or XT.Calendar.xnys()
    clock = TL.Clock(0)
    door = TL.Door(clock, source, cal)
    instants = _moments(strategy, [name], door, source, cal, start, end)
    res = Result(name)
    book = M.Book()
    state = _copy.deepcopy(strategy.initial_state())
    prev = None
    for T in instants:
        if prev is not None:
            try:
                book, assumed = M.advance(book, name, prev, T, source, cal, mode, unclear, stats=res.settled)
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
            M.place(book, od, T, cal)
        state = d.state
        res.decisions += 1
        prev = T
    if until is not None and res.halted is None and prev is not None and until > prev:
        try:
            book, assumed = M.advance(book, name, prev, until, source, cal, mode, unclear, stats=res.settled)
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
    part = run(strategy, name, TL.Truncated(source, cal, cut), cal, until=cut, **kw)   # the data as it stood at the cut, the book carried to it
    key = lambda r: [(f["t"], f["t_end"], f["side"], f["qty"], round(f["price"], 9), f["why"], f.get("assumed")) for f in r.fills if f["t_end"] <= cut]
    a, b = key(full), key(part)
    if a == b:
        return len(a), None
    k = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return len(a), {"index": k, "full": a[k] if k < len(a) else None, "cut": b[k] if k < len(b) else None, "n": (len(a), len(b))}



@dataclass
class ManyResult:
    fills: dict = field(default_factory=dict)       # name -> its fills, in the matcher's order (only names that traded)
    books: dict = field(default_factory=dict)       # name -> its matcher book at the end (only names that traded or rest orders)
    assumed: list = field(default_factory=list)
    halted: dict = None                             # {"at", "why"}: the run stopped there; nothing after `at` is reported
    decisions: int = 0
    settled: dict = field(default_factory=dict)


class _Books(dict):
    """The books a strategy sees at an instant: a copy of each that holds a position, rests an order, or filled since the strategy last
    saw it (a name sold at an open is flat with nothing resting by the next decision - its sale must still reach the strategy); any
    other name is an empty book."""

    def __missing__(self, name):
        return M.Book()


def run_many(strategy, names, source, cal=None, start=None, end=None, mode="auto", unclear="stopped", progress=None):
    """THE RUN OVER MANY NAMES: run's loop with one matcher book per name in `names` (every name the strategy may trade). The schedule
    is the strategy's instants over the sessions any of the names trades in, in [start, end], never past the data. At an instant the
    strategy sees the door (the closed candles of any name) and a copy of the books (_Books: every book that holds, rests or filled since
    the last decision); it answers Decision(place=((name, order),
    ...), cancel=True for every book or {name: True | order ids}). Between two instants each book with live orders is carried by the
    matcher over its own name's candles; a market that cannot be told stops the run, naming the name. progress(k, n) at each instant.
    Returns a ManyResult."""
    cal = cal or XT.Calendar.xnys()
    names = list(names)
    clock = TL.Clock(0)
    door = TL.Door(clock, source, cal)
    instants = _moments(strategy, names, door, source, cal, start, end)
    res = ManyResult()
    books = {n: M.Book() for n in names}
    shown = {}                                                     # name -> the fills the strategy has been shown
    state = _copy.deepcopy(strategy.initial_state())
    if instants:
        prev = None
        for k, T in enumerate(instants):
            if progress is not None:
                progress(k, len(instants))
            if prev is not None:
                for n in names:
                    if not books[n].orders:
                        continue
                    try:
                        books[n], assumed = M.advance(books[n], n, prev, T, source, cal, mode, unclear, stats=res.settled)
                    except M.Halt as ex:
                        res.halted = {"at": prev, "why": "%s: %s" % (n, ex)}
                        break
                    res.assumed += assumed
                if res.halted is not None:
                    break
            clock.advance(T)
            seen = _Books({n: b.clone() for n, b in books.items() if b.orders or abs(b.pos) > 1e-12 or len(b.fills) != shown.get(n, 0)})
            for n in seen:
                shown[n] = len(books[n].fills)
            try:
                d = strategy.decide(door, seen, _copy.deepcopy(state))
            except TL.NoData as ex:
                res.halted = {"at": T, "why": str(ex)}
                break
            if d.cancel is True:
                for b in books.values():
                    b.orders = []
            elif d.cancel:
                for n, c in d.cancel.items():
                    if c is True:
                        books[n].orders = []
                    else:
                        gone = set(c)
                        books[n].orders = [od for od in books[n].orders if od.id not in gone]
            for n, od in d.place:
                if n not in books:
                    raise ValueError("an order for %s, not one of the run's names" % n)
                M.place(books[n], od, T, cal)
            state = d.state
            res.decisions += 1
            prev = T
    res.books = {n: b for n, b in books.items() if b.fills or b.orders}
    res.fills = {n: b.fills for n, b in books.items() if b.fills}
    return res


class _One(Strategy):
    """A rig wrapper: a one-name strategy speaking run_many's words (its book by name, its orders named)."""

    def __init__(self, inner, name):
        self.inner, self.name = inner, name
        self.size, self.before_close, self.since = inner.size, inner.before_close, inner.since

    def initial_state(self):
        return self.inner.initial_state()

    def decide(self, door, books, state):
        d = self.inner.decide(door, books[self.name], state)
        return Decision(place=tuple((self.name, od) for od in d.place), cancel=({self.name: d.cancel} if d.cancel else False), state=d.state)


_DAY = XT.size_named(1, "day")                  # the rigs' strategies decide on the trading day's candles


class _Higher(Strategy):
    """A rig strategy over two names: hold the one that closed higher, switch at the next open; it notes every fill it is shown."""
    size = _DAY

    def __init__(self, names):
        self.names = names
        self.seen, self._nf = [], {}

    def decide(self, door, books, state):
        for n, b in books.items():
            for f in b.fills[self._nf.get(n, 0):]:
                self.seen.append((n, f["t"], f["side"]))
            self._nf[n] = len(b.fills)
        last = {n: door.candles(n, self.size).last()["c"] for n in self.names}
        want = max(self.names, key=lambda n: last[n])
        place = []
        for n in self.names:
            if n != want and books[n].pos > 0:
                place.append((n, M.Order("SELL", "MOO", qty=books[n].pos, why="switch")))
        if books[want].pos <= 0:
            place.append((want, M.Order("BUY", "MOO", qty=1.0, why="switch")))
        return Decision(place=tuple(place), cancel=True)


class _Breakout(Strategy):
    """A rig strategy: flat - a buy stop at the last five days' high with a stop below the fill and one at the five days' low attached;
    held - a stop trailing the close, and after six sessions a sale at the next close."""
    size = _DAY

    def __init__(self, name, look=5, stop=0.01, hold=6):
        self.name, self.look, self.stop, self.hold = name, look, stop, hold

    def initial_state(self):
        return 0

    def decide(self, door, book, state):
        v = door.candles(self.name, self.size)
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
    """n sessions of hand-made candles from `first`: each trading day's candle and its finest candles (timeline.synth_day)."""
    import random
    rng = random.Random(seed)
    k0 = cal.index(first)
    whole, fine, px = [], [], 100.0
    for d in cal.dates[k0:k0 + n]:
        dy, mm = TL.synth_day(cal, d, px, rng, step=step, gaps=gaps)
        whole.append(dy)
        fine += mm
        px = dy["c"] * (1 + rng.gauss(0, 0.004))                   # an overnight move: the next day opens elsewhere
    return whole, fine


def _src(whole, fine=()):
    """A tape as a source: the trading day's candles and the finest ones."""
    return TL.TapeSource({"T": [(_DAY, whole), (XT.size_named(1, "minute"), list(fine))]})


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
    whole, fine = _tape(cal, "2024-01-02", 60, 5)
    src = _src(whole, fine)
    dates = [r["date"] for r in whole]

    class LeakToday(Strategy):
        size = "1h"                                                  # decides at each hour's end inside the session

        def decide(self, door, book, state):
            door.candles("T", _DAY).at(XT.wall(door.now())[:10])
            return Decision()

    class LeakFiner(LeakToday):
        def decide(self, door, book, state):
            v = door.candles("T", door.finest("T"))
            v[len(v)]
            return Decision()

    class LeakTomorrow(Strategy):
        size = _DAY

        def decide(self, door, book, state):
            last = door.candles("T", _DAY).last()["date"]
            door.candles("T", _DAY).at(cal.dates[cal.index(last) + 1])
            return Decision()

    chk("ILLEGAL in a run: a strategy deciding at an hour's end and reading today's trading-day candle stops the run with LookAhead", raises(lambda: run(LeakToday(), "T", src, cal), TL.LookAhead) is not None)
    chk("ILLEGAL in a run: a strategy reading the finest candle after the last one known stops the run with LookAhead", raises(lambda: run(LeakFiner(), "T", src, cal), TL.LookAhead) is not None)
    chk("ILLEGAL in a run: a strategy reading the next day's candle at the end of a trading day stops the run with LookAhead", raises(lambda: run(LeakTomorrow(), "T", src, cal), TL.LookAhead) is not None)

    class CloseToday(Strategy):
        size = _DAY

        def decide(self, door, book, state):
            day = door.candles("T", _DAY).last()["date"]
            return Decision(place=(M.Order("BUY", "MOC", session=day),))

    msg = raises(lambda: run(CloseToday(), "T", src, cal), TL.IllegalOrder)
    chk("ILLEGAL: a buy at a day's close decided once its candle has ended (midnight) is refused - its cutoff passed at 15:50", msg is not None and "15:50" in msg, str(msg))

    class AtClose(Strategy):
        size = _DAY
        before_close = True

        def decide(self, door, book, state):
            now = door.now()
            today = XT.wall(now)[:10]
            if today == dates[3] and XT.wall(now)[-5:] == "15:49" and book.pos == 0:
                return Decision(place=(M.Order("BUY", "MOC", session=today, why="at the close"),), state=state)
            return Decision(state=state)

    r5 = run(AtClose(), "T", src, cal)
    chk("a buy at the close decided a minute before the cutoff (15:49) on the prices known then is legal and fills at that day's closing auction",
        [(f["session"], f["price"], f["res"]) for f in r5.fills] == [(dates[3], whole[3]["c"], "close")] and r5.halted is None, str(r5.fills[:1]))
    key = lambda r: [(f["session"], f["side"], round(f["price"], 9), f["why"], f.get("assumed")) for f in r.fills]
    same = 0; n_f = 0; n_a = 0; first_bad = None
    for seed in (5, 6, 7, 8):
        dly, mns = _tape(cal, "2024-01-02", 60, seed, gaps=True)
        s_ = _src(dly, mns)
        for stop in (0.004, 0.01):
            a_ = run(_Breakout("T", stop=stop), "T", s_, cal, mode="auto")
            t_ = run(_Breakout("T", stop=stop), "T", s_, cal, mode="ticks")
            ok_ = key(a_) == key(t_) and [x["t"] for x in a_.assumed] == [x["t"] for x in t_.assumed] and a_.halted is None and t_.halted is None
            same += ok_; n_f += len(a_.fills); n_a += len(a_.assumed)
            if not ok_ and first_bad is None:
                first_bad = (seed, stop, next(((x, y) for x, y in zip(key(a_), key(t_)) if x != y), None))
    chk("EVENT TO EVENT == EVERY CANDLE: the same strategy settled by the trading day's candle where it can tell and opened into its finest candles where it cannot gives exactly the fills and the assumptions of a walk through every finest candle (8 runs over candles that jump between each other, %d fills, %d unclear candles)" % (n_f, n_a),
        same == 8 and n_f >= 60, str(first_bad))
    ra = run(_Breakout("T"), "T", src, cal)
    by = {r["date"]: r for r in whole}
    inside = all(by[f["session"]]["l"] - 1e-9 <= f["price"] <= by[f["session"]]["h"] + 1e-9 for f in ra.fills)
    at_open = all(abs(f["price"] - by[f["session"]]["o"]) < 1e-9 for f in ra.fills if f["at_open"])
    chk("every fill lies inside its day's range; every fill at an open is that day's open", inside and at_open)
    at_level = [f for f in ra.fills if not f["at_open"] and f["res"] != "close"]
    nd, nm = ra.settled.get("coarse", 0), ra.settled.get("finest", 0)
    chk("every fill at a level inside a day is priced from that day's finest candles, never from a coarser one (%d fills); the stretches no order reached were settled by their candle (%d by a coarser candle, %d walked at the finest prices)" % (len(at_level), nd, nm),
        len(at_level) > 5 and not any(f["coarse"] for f in at_level) and nd > 0 and nm > 0)
    found = None
    for seed in range(5, 80):
        dly, mns = _tape(cal, "2024-01-02", 60, seed, gaps=True)
        rn = run(_Breakout("T", stop=0.03), "T", _src(dly), cal)
        rm = run(_Breakout("T", stop=0.03), "T", _src(dly, mns), cal)
        halt_day = rn.halted and rn.halted["why"].split(":")[0].split()[-1]
        before = lambda r: [(f["session"], f["side"], round(f["price"], 9), f["why"]) for f in r.fills if halt_day and f["session"] < halt_day]
        if rn.halted and len(before(rn)) >= 1:
            found = (seed, rn, rm, halt_day, before(rn) == before(rm), len(before(rn)))
            break
    chk("NO DATA, NO RESULT: without its finest candles the run stops at the first day that needs them and names it (%s); every fill before that day is the run with them's own (%s fills, tape %s)" % (found and found[1].halted["why"], found and found[5], found and found[0]),
        found is not None and "no finer candles" in found[1].halted["why"] and found[4] and all(f["session"] <= found[3] for f in found[1].fills))
    # THE SETTING IN A RUN: a buy stop at 100 whose attached stop sits at the buy price, bought in a minute whose low is below 100 and close above it
    D = cal.dates[cal.index("2024-03-04"):cal.index("2024-03-04") + 6]
    flat = lambda d, p: {"date": d, "o": p, "h": p, "l": p, "c": p}
    dd = [flat(D[0], 99.0), None, flat(D[2], 101.0), flat(D[3], 101.0), None, flat(D[5], 102.0)]
    M_ = XT.size_of("1m")[1].length                                  # the rig lays its finest candles one after another
    op1 = cal.open(D[1])
    m1 = [{"t": op1, "o": 99.0, "h": 99.5, "l": 99.0, "c": 99.8}, {"t": op1 + M_, "o": 99.8, "h": 100.5, "l": 99.7, "c": 100.2}, {"t": op1 + 2 * M_, "o": 100.2, "h": 101.0, "l": 100.1, "c": 101.0}]
    dd[1] = {"date": D[1], "o": 99.0, "h": 101.0, "l": 99.0, "c": 101.0}
    op4 = cal.open(D[4])
    m4 = [{"t": op4, "o": 101.0, "h": 101.5, "l": 100.8, "c": 101.2}, {"t": op4 + M_, "o": 101.2, "h": 102.0, "l": 101.1, "c": 102.0}]
    dd[4] = {"date": D[4], "o": 101.0, "h": 102.0, "l": 100.8, "c": 102.0}
    src2 = _src(dd, m1 + m4)

    class Floor(Strategy):
        size = _DAY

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
    chk("THE SETTING 'stopped' in a run: the buy's candle cannot say whether its own-price stop fired - taken as fired (sold at 100 in it, labelled assumed, recorded once); the next trade is untouched",
        fk(rs) == [(D[1], "BUY", 100.0, "entry", None), (D[1], "SELL", 100.0, "floor", "stopped"), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rs.assumed) == 1 and rs.halted is None, str(fk(rs)))
    chk("THE SETTING 'held' in a run: the same candle taken as held - sold at the next close 101 instead; the choice recorded",
        fk(rh) == [(D[1], "BUY", 100.0, "entry", None), (D[2], "SELL", 101.0, "out", None), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rh.assumed) == 1, str(fk(rh)))
    chk("THE SETTING 'halt' in a run: the run stops at that candle, names it, and reports nothing after", rx.halted is not None and "09:31" in rx.halted["why"] and all(f["session"] < D[1] for f in rx.fills), str(rx.halted))
    # UNTIL (2026-10-02, the paper book's model): a weekly strategy's book carried to a mid-week close by the matcher alone
    class _Weekly(Strategy):
        size = "1W"

        def decide(self, door, book, state):
            if book.pos == 0:
                return Decision(place=(M.Order("BUY", "MOO", why="in"),), cancel=True)
            return Decision(place=(M.Order("SELL", "MOO", qty=book.pos, why="out"),), cancel=True)

    wend = lambda d: XT.span(cal, XT.stretch(cal, d, d)[0], "1W")[1] == XT.stretch(cal, d, d)[1]   # a week's last trading day
    wk = [d for d in dates if wend(d)]
    mids = [d for d in dates[dates.index(wk[2]) + 1:] if not wend(d)][:12]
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
    one = run(_Breakout("T"), "T", src, cal)
    many = run_many(_One(_Breakout("T"), "T"), ["T"], src, cal)
    fkey = lambda fs: [(f["t"], f["side"], f["qty"], round(f["price"], 9), f["why"], f.get("assumed")) for f in fs]
    chk("MANY NAMES, ONE NAME: run_many over one name equals run, fill for fill (%d fills)" % len(one.fills),
        len(one.fills) > 4 and fkey(many.fills.get("T", [])) == fkey(one.fills) and many.decisions == one.decisions, str((len(one.fills), len(many.fills.get("T", [])))))
    k2 = cal.index("2025-03-03")
    dd = cal.dates[k2:k2 + 10]
    ca = [10, 11, 12, 13, 14, 9, 8, 7, 15, 16]
    cb = [12.5] * 10                                            # no tie with A (a tie goes to the first name)
    two = TL.TapeSource({"A": [(_DAY, [{"date": d, "o": c + 0.25, "h": c + 1, "l": c - 1, "c": c} for d, c in zip(dd, ca)])],
                         "B": [(_DAY, [{"date": d, "o": c - 0.25, "h": c + 1, "l": c - 1, "c": c} for d, c in zip(dd, cb)])]})
    hi = _Higher(["A", "B"])
    rot = run_many(hi, ["A", "B"], two, cal)
    seq = sorted([(f["t"], n, f["side"], f["price"]) for n, fs in rot.fills.items() for f in fs])
    want = [(cal.open(dd[1]), "B", "BUY", 12.25), (cal.open(dd[4]), "A", "BUY", 14.25), (cal.open(dd[4]), "B", "SELL", 12.25),
            (cal.open(dd[6]), "A", "SELL", 8.25), (cal.open(dd[6]), "B", "BUY", 12.25), (cal.open(dd[9]), "A", "BUY", 16.25), (cal.open(dd[9]), "B", "SELL", 12.25)]
    chk("MANY NAMES, A ROTATION: hold the higher close, switch at the next open - B from day 1, A from day 4 (13 > 12.5 at day 3), B from day 6, A from day 9; each at its own open",
        seq == want and rot.halted is None, str(seq))
    chk("every fill reaches the strategy: a name sold at an open and flat by the next decision still shows its sale (the strategy saw all %d fills)" % len(seq),
        sorted(hi.seen) == sorted((n, f["t"], f["side"]) for n, fs in rot.fills.items() for f in fs), str(sorted(hi.seen)))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
