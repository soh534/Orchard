"""THE RUN LOOP (a time-step simulation, the core of every study and strategy result in the app). A strategy is run over one name the only way the engine allows:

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
              engine step 5 - a board, a holding).
  Run         the loop's state, so a run continues when more data comes (2026-10-11): the engine never looks ahead, so the run to a later
              moment begins with the run to an earlier one, decision for decision - Run.go(source) decides from its last decision on, and
              keeps a copy of itself as it stood at a moment (keep_at) to continue from later.

Run: python simulate.py"""
import copy as _copy
import pickle
import sys
from dataclasses import dataclass, field

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import matcher as M
import exchange_time as XT
import timeline as TL
import trades as T


@dataclass
class Decision:
    place: tuple = ()               # orders to place (matcher.Order; attached orders as matcher.Child in .children)
    cancel: object = False          # True: cancel every resting order first; a collection of order ids: cancel those
    state: object = None            # the strategy's own memory, carried to its next decision


_DAY = XT.size_named(1, "day")   # the calendar's trading day, as a size of the one cut


class Strategy:
    """Decides at its moments from what the door shows, its book and its own state; never reads prices any other way. `size`: the candles
    it decides on; `before_close`: it decides a minute before their close is set (its execution acts at the close) instead of at their
    end - the run loop works the moments out (execution.decision_time), one rule at every size, over the whole history of what it reads
    (each series from its first candle: whether it holds at a moment depends on every signal before it)."""
    size = None
    before_close = False

    def reads(self, names):
        """The series the strategy decides from (default: the names it trades) - the run decides only once every one exists (Source.born)."""
        return list(names)

    def decision_sizes(self):
        """The candle sizes whose ends it decides at (default: its own) - a rule reading several decides at each one's."""
        return [self.size]

    def decides_from(self, borns):
        """The moment it decides from, given when each series it reads exists (default: once every one does)."""
        return max(borns)

    def initial_state(self):
        return None

    def decide(self, door, book, state):
        return Decision(state=state)


class Each(Strategy):
    """A STRATEGY OF EACH NAME, STEPPED TOGETHER: one strategy per name (`of`: {name: its strategy}, all of one candle size and one
    decision time, given), each deciding at its own moments (its own schedule, as a run over that name alone has it), on its own book,
    with its own memory - the books carried by one matcher loop over the union of the moments. `at(door, books, T)` is told every book as
    of each moment before the names due there decide: what the names hold together (rule_strategy.Members: the value of a group's
    position). A name whose market cannot be told, or whose data a decision needs does not exist, stops alone, naming itself
    (Run.halts): the others go on, as their own runs would."""

    def __init__(self, of, size, before_close):
        self.of = dict(of)
        self.size, self.before_close = size, before_close

    def initial_state(self):
        return {n: s.initial_state() for n, s in self.of.items()}

    def at(self, door, books, T):
        return None


@dataclass
class Result:
    name: str
    fills: list = field(default_factory=list)       # every fill; a fill an unclear candle decided carries "assumed": the setting's value
    assumed: list = field(default_factory=list)     # every unclear candle: when, the choice, the fills chosen and those passed over
    halted: dict = None                             # {"at", "why"}: the run stopped there; nothing after `at` is reported
    book: M.Book = None
    decisions: int = 0
    settled: dict = field(default_factory=dict)     # the matcher's count: session stretches settled by a coarser candle ("coarse"), walked at the finest prices ("finest")
    knowing: object = None                          # () -> THE MOMENT THE RUN IS KNOWN THROUGH (Run.known, asked through `known`)

    @property
    def known(self):
        """THE MOMENT THE RUN IS KNOWN THROUGH (Run.known), computed when it is asked (a run on the chart never asks it): its state at a
        moment after it is not known yet. None when the run was given no moment and its source has no clock."""
        return self.knowing() if self.knowing is not None else None


def _moments(strategy, names, door, source, cal, end=None, after=None):
    """THE SCHEDULE (one rule at every size, 2026-10-11): for each series the strategy decides from (Strategy.reads - the names it trades,
    or a basket's line), every candle of each size it decides at whose decision moment is at or before the moment `end` - decided at its end once the data
    reaches it (the door's own rule: candles.reduce's ok - up to the first the data does not reach), or a minute before its close is set
    (execution.decision_time) where the data reaches that moment - after the candle began, from the moment every series it reads exists
    (Source.born). The candles are the door's own (one build for the schedule and the strategy's reading). The session under way (the
    trading day of the source's latest moment) is read only when a decision could fall inside it - its feed costs a call per name. `after`: the
    moments after it alone (a run continued from its last decision). EVERY CANDLE OF A SERIES AT ONCE (2026-11-06: a run over the S&P walked
    1,940 candles a name in the interpreter, 0.5 s a step, to keep about one): execution.decision_times over the series' columns."""
    import execution as E
    bs = [b for b in (source.born(n) for n in strategy.reads(names)) if b is not None]
    b0 = strategy.decides_from(bs) if bs else None
    sizes = strategy.decision_sizes()
    latest = source.latest()
    bound = np.iinfo(np.int64).max if latest is None else latest
    sp = None if latest is None else XT.span(cal, latest, _DAY)
    if sp is not None:
        under = sp[0]                                             # the trading day under way begins
        if not any(under < E.decision_time(cal, e, strategy.before_close) <= latest for sz in sizes for _s, e in XT.spans(cal, under, latest, sz, TL.SESSION)):
            bound = under
    out = []
    import derivations as _dv
    for n in strategy.reads(names):                               # the series it decides from: their candles' ends are its moments
        _dv.check()                                               # the asking job's cancellation ends the schedule here (a run over many names reads each before any decision)
        for sz in sizes:
            s_ = door.series(n, sz)
            s_.extend(bound)
            st, en = s_.cols["start"], s_.cols["end"]
            t = E.decision_times(cal, en, strategy.before_close)
            stop = np.flatnonzero((t > bound) | ((t >= en) & ~np.asarray(s_.cols["ok"], dtype=bool)))   # past the bound, or a candle the data does not reach: the door knows none from here
            j = int(stop[0]) if len(stop) else len(t)
            t, st, en = t[:j], st[:j], en[:j]
            keep = t > st
            if end is not None:
                keep &= t <= end
            if b0 is not None:
                keep &= t >= b0
            if after is not None:
                keep &= t > after
            inside = t < en                                       # a decision inside the candle: the data must reach that moment
            if inside.any():
                keep &= ~inside | (s_.seens()[:j] >= t)
            out.append(t[keep])
    return np.unique(np.concatenate(out)).tolist() if out else []


def run(strategy, name, source, cal=None, end=None, mode="auto", unclear="stopped", until=None):
    """The strategy over one name, decision moment by decision moment (see the module head); with `until`, the book carried from the
    last decision to that moment by the matcher alone (no decision in between - the data must reach it). Returns a Result."""
    r = Run(strategy, [name], cal, mode, unclear, one=True)
    r.go(source, end)
    return r.result(source, until)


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
    halts: dict = field(default_factory=dict)       # name -> {"at", "why"}: an Each run's name that stopped there alone
    knowing: object = None                          # () -> THE MOMENT THE RUN IS KNOWN THROUGH (Run.known, asked through `known`)

    @property
    def known(self):
        """THE MOMENT THE RUN IS KNOWN THROUGH (Run.known), computed when it is asked (a run on the chart never asks it): its state at a
        moment after it is not known yet. None when the run was given no moment and its source has no clock."""
        return self.knowing() if self.knowing is not None else None

    def of(self, name):
        """One name's part of an Each run, as that name's own run says it (a Result)."""
        b = self.books.get(name)
        h = self.halts.get(name)
        return Result(name, fills=list(b.fills) if b is not None else [], halted=h, book=b, decisions=self.decisions, knowing=self.knowing)


class _Books(dict):
    """The books a strategy sees at an instant: a copy of each that holds a position, rests an order, or filled since the strategy last
    saw it (a name sold at an open is flat with nothing resting by the next decision - its sale must still reach the strategy); any
    other name is an empty book."""

    def __missing__(self, name):
        return M.Book()


def run_many(strategy, names, source, cal=None, end=None, mode="auto", unclear="stopped", progress=None, until=None):
    """THE RUN OVER MANY NAMES: run's loop with one matcher book per name in `names` (every name the strategy may trade). The schedule
    is the strategy's instants over the sessions any of the names trades in, to the moment `end`, never past the data. At an instant the
    strategy sees the door (the closed candles of any name) and a copy of the books (_Books: every book that holds, rests or filled since
    the last decision); it answers Decision(place=((name, order),
    ...), cancel=True for every book or {name: True | order ids}). Between two instants each book with live orders is carried by the
    matcher over its own name's candles; a market that cannot be told stops the run, naming the name. progress(k, n, T) at each
    decision: the k-th of n, at the moment T. `until`: each book carried past the last decision to that moment by the matcher alone (a strategy that decides rarely: its last orders fill long before any next decision).
    Returns a ManyResult."""
    r = Run(strategy, names, cal, mode, unclear, one=False)
    r.go(source, end, progress=progress)
    return r.result(source, until)


class Run:
    """A RUN THAT CAN BE CONTINUED (computed once, then only the new candles added): the run loop's state - the strategy,
    one matcher book per name, its memory, the last decision - so that more data continues it instead of starting it again (the engine
    never looks ahead: the run to a later moment begins with the run to an earlier one, decision for decision). `one`: the strategy speaks
    one book (run's), else a book per name (run_many's)."""

    def __init__(self, strategy, names, cal=None, mode="auto", unclear="stopped", one=True):
        self.strategy, self.names, self.one = strategy, list(names), one
        self.cal = cal or XT.Calendar.xnys()
        self.mode, self.unclear = mode, unclear
        self.books = {n: M.Book() for n in self.names}
        self.shown = {}                                            # name -> the fills the strategy has been shown (run_many's)
        self.state = _copy.deepcopy(strategy.initial_state())
        self.prev = None                                           # the last decision's moment
        self.decisions, self.assumed, self.settled, self.halted = 0, [], {}, None
        self.each = isinstance(strategy, Each)                     # each name its own strategy, its own moments (Each)
        self.halts = {}                                            # name -> {"at", "why"}: that name stopped there alone (an Each run's)
        self._door = None

    def __getstate__(self):
        """What a run is, without the data it read: the calendar comes back as the one calendar, the door never (a run continues on the
        data it is given next)."""
        d = dict(self.__dict__)
        d.pop("cal", None)
        d["_door"] = None
        return d

    def __setstate__(self, d):
        self.__dict__.update(d)
        self.cal = XT.Calendar.xnys()

    def dumps(self):
        """The run as it stands, as bytes (pickle: a run of years copied in a fraction of a second; deepcopy took seconds)."""
        return pickle.dumps(self, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def loads(b):
        return pickle.loads(b)

    def copy(self):
        """The run as it stands, its own."""
        return Run.loads(self.dumps())

    def go(self, source, end=None, keep_at=None, progress=None, stages=None):
        """Decide at every moment after the last decision, as far as the data reaches (at or before the moment `end` when given). `keep_at`: a
        moment - returns the run as it stood at its last decision at or before it, as bytes (Run.loads; None when the run stopped before
        it). `stages`: (moments in order, crossed) - each moment's stage handed to `crossed(its last decision's moment, the run as it stood there, as
        bytes)` the moment the run crosses it, one argument for the one facility - once for each decision that is the last at or before one of them, so a caller holds every stage crossed whatever ends the run after
        (a cancel raised from `progress`). What a stage read ends at that decision, whatever moment asked for it; a moment before the run's first decision has no stage and is passed. `progress(k, n, T)` before each decision: the k-th of the n to make, at the moment T."""
        door = self._door = TL.Door(TL.Clock(self.prev or 0), source, self.cal)
        self._end = end
        if self.each:                                              # each name at its own moments, as its own run's schedule
            own = {n: set(_moments(self.strategy.of[n], [n], door, source, self.cal, end, self.prev)) for n in self.names}
            instants = sorted(set().union(*own.values())) if own else []
        else:
            instants = _moments(self.strategy, self.names, door, source, self.cal, end, self.prev)
        ends = self._ends = {n: source.ended(n) for n in self.names}   # each name's life's end (Source.ended): None while it lives
        walk = M.Sessions(source, self.cal)                        # THE SESSIONS OF THIS WALK (matcher.Sessions): each session the books stand in read once, whatever the steps inside it; this walk's alone, never in a stage
        kept = None
        due, crossed = (list(stages[0]), stages[1]) if stages is not None else ([], None)
        last = [None]

        def stage_at(before):
            """The moments before the next decision: this one state stands for those at or after the last decision, once."""
            stands = False
            while due and (before is None or due[0] < before):
                stands = stands or (self.prev is not None and self.prev <= due[0])
                due.pop(0)
            if stands and last[0] != self.prev:
                last[0] = self.prev
                crossed(self.prev, self.dumps())
        for k, T in enumerate(instants):
            if progress is not None:
                progress(k, len(instants), T)
            if keep_at is not None and kept is None and T > keep_at:
                kept = self.dumps()                                # as it stood at its last decision at or before keep_at
            stage_at(T)
            if self.prev is not None:
                for n in self.names:
                    if not self.books[n].orders or n in self.halts:
                        continue
                    try:
                        self.books[n], assumed = M.advance(self.books[n], n, self.prev, T, walk, self.mode, self.unclear, stats=self.settled)
                    except M.Halt as ex:
                        if self.each:
                            self.halts[n] = {"at": self.prev, "why": str(ex)}
                            continue
                        self.halted = {"at": self.prev, "why": ("%s: %s" % (n, ex)) if not self.one else str(ex)}
                        break
                    self.assumed += assumed
                if self.halted is not None:
                    break
                self._lives(ends, walk, self.prev, T)
                if self.halted is not None:
                    break
            door._clock.advance(T)
            if self.each:
                self._each_decide(door, T, [n for n in self.names if T in own[n] and n not in self.halts])
                self.decisions += 1
                self.prev = T
                continue
            if self.one:
                view = self.books[self.names[0]].clone()
            else:
                view = _Books({n: b.clone() for n, b in self.books.items() if b.orders or abs(b.pos) > 1e-12 or len(b.fills) != self.shown.get(n, 0)})
                for n in view:
                    self.shown[n] = len(self.books[n].fills)
            try:
                d = self.strategy.decide(door, view, self.state)    # its own memory, replaced by the one it returns
            except TL.NoData as ex:                               # NO DATA, NO RESULT: what the strategy must read does not exist - the run stops there, naming it
                self.halted = {"at": T, "why": str(ex)}
                break
            self._apply(d, T)
            for n, e in ends.items():
                if e is not None and e <= T:
                    self.books[n].orders = []                      # a name whose life has ended takes no orders: none could ever fill
            self.state = d.state
            self.decisions += 1
            self.prev = T
        self._door = None
        if keep_at is not None and kept is None and self.halted is None and self.prev is not None and self.prev <= keep_at:
            kept = self.dumps()
        if self.halted is None:
            stage_at(None)
        if self.halted is None and self.prev is not None:          # a life that ended after the last decision, inside what the data reaches
            self._lives(ends, walk, self.prev, end if end is not None else source.latest(), carry=True)
        return kept

    def _each_decide(self, door, T, due):
        """AN Each RUN'S MOMENT: the strategy told every book as it stands at T, then each name due at T decides on its own book with its
        own memory, as its own run would (a decision that finds no data stops that name alone)."""
        self.strategy.at(door, self.books, T)
        for n in due:
            try:
                d = self.strategy.of[n].decide(door, self.books[n].clone(), self.state[n])
            except TL.NoData as ex:
                self.halts[n] = {"at": T, "why": str(ex)}
                continue
            b = self.books[n]
            if d.cancel is True:
                b.orders = []
            elif d.cancel:
                gone = set(d.cancel)
                b.orders = [od for od in b.orders if od.id not in gone]
            for od in d.place:
                M.place(b, od, T, self.cal)
            e = self._ends.get(n)
            if e is not None and e <= T:
                b.orders = []                                      # a name whose life has ended takes no orders: none could ever fill
            self.state[n] = d.state

    def _lives(self, ends, walk, t0, t1, carry=False):
        """AN INSTRUMENT'S LIFE ENDS: CASH AT ITS LAST CLOSE: each name whose life ended
        inside (t0, t1] (Source.ended; t1 None: no bound) - the market carried to its end first when `carry` (past the run's last
        decision: its resting orders' last fills), then its orders gone and the position it holds closed at its last close
        (matcher.life_end). `walk`: the walk's sessions (matcher.Sessions) - its source the one the life's end is read from."""
        for n in self.names:
            e = ends.get(n)
            b = self.books[n]
            if e is None or e <= t0 or (t1 is not None and e > t1) or (abs(b.pos) <= 1e-12 and not b.orders) or n in self.halts:
                continue
            try:
                if carry and b.orders:
                    b, assumed = M.advance(b, n, t0, e, walk, self.mode, self.unclear, stats=self.settled)
                    self.assumed += assumed
                self.books[n] = M.life_end(b, n, e, walk.src, self.cal)
            except M.Halt as ex:
                if self.each:
                    self.halts[n] = {"at": t0, "why": str(ex)}
                    continue
                self.halted = {"at": t0, "why": ("%s: %s" % (n, ex)) if not self.one else str(ex)}
                return

    def _apply(self, d, T):
        if self.one:
            b = self.books[self.names[0]]
            if d.cancel is True:
                b.orders = []
            elif d.cancel:
                gone = set(d.cancel)
                b.orders = [od for od in b.orders if od.id not in gone]
            for od in d.place:
                M.place(b, od, T, self.cal)
            return
        if d.cancel is True:
            for b in self.books.values():
                b.orders = []
        elif d.cancel:
            for n, c in d.cancel.items():
                if c is True:
                    self.books[n].orders = []
                else:
                    gone = set(c)
                    self.books[n].orders = [od for od in self.books[n].orders if od.id not in gone]
        for n, od in d.place:
            if n not in self.books:
                raise ValueError("an order for %s, not one of the run's names" % n)
            M.place(self.books[n], od, T, self.cal)

    def known(self, source, t):
        """THE MOMENT THE RUN IS KNOWN THROUGH, ASKED AT THE MOMENT t (A RUN SAYS HOW FAR IT IS DECIDED): the least, over every series it
        decides from and every size it decides at, of how far that series' data of that size reaches by t (Source.reached - the door's own
        rule, the one _moments stops by). At or past t: everything the run decides on by t is known; short of it, its state at t is not yet
        a fact (the run stopped where its data did, and says so)."""
        pairs = [(r_, sz) for n in self.names for r_ in self.strategy.of[n].reads([n]) for sz in self.strategy.of[n].decision_sizes()] if self.each             else [(n, sz) for n in self.strategy.reads(self.names) for sz in self.strategy.decision_sizes()]
        return min((int(source.reached(n, t, sz)) for n, sz in pairs), default=int(t))

    def result(self, source=None, until=None):
        """What the run says so far (a Result for one name, a ManyResult for several), with the moment it is known through (known: at
        `until`, else at the end it was run to - None when it was given none and its source has no clock); `until`: each book carried past
        the last decision to that moment by the matcher alone, the run itself still continuable from its last decision. A RESULT OWNS ITS BOOKS
        (2026-12-16): each a copy made here, once, so the run going on (its orders replaced at its next decision) never moves a result handed out."""
        asked = until if until is not None else getattr(self, "_end", None)
        if asked is None and source is not None:
            asked = source.horizon() if source.horizon() is not None else source.latest()
        knowing = (lambda: self.known(source, asked)) if (source is not None and asked is not None) else None
        if not self.one:
            res = ManyResult(assumed=list(self.assumed), halted=self.halted, decisions=self.decisions, settled=dict(self.settled), halts=dict(self.halts), knowing=knowing)
            walk = M.Sessions(source, self.cal)                    # this call's own walk past the last decision
            books = {n: b.clone() for n, b in self.books.items()}   # the result's own (A RESULT OWNS ITS BOOKS)
            if until is not None and self.halted is None and self.prev is not None and until > self.prev:
                for n, b in books.items():
                    if not b.orders or n in self.halts:
                        continue
                    try:
                        books[n], assumed = M.advance(b, n, self.prev, until, walk, self.mode, self.unclear, stats=res.settled)
                        res.assumed += assumed
                        e = source.ended(n) if self.each else None
                        if e is not None and self.prev < e <= until:
                            books[n] = M.life_end(books[n], n, e, source, self.cal)   # its life ended on the way: cash at its last close, as its own run's
                    except M.Halt as ex:
                        if self.each:
                            res.halts[n] = {"at": self.prev, "why": str(ex)}
                            continue
                        res.halted = {"at": self.prev, "why": "%s: %s" % (n, ex)}
                        break
            res.books = {n: b for n, b in books.items() if b.fills or b.orders}
            res.fills = {n: b.fills for n, b in books.items() if b.fills}
            return res
        name = self.names[0]
        res = Result(name, assumed=list(self.assumed), halted=self.halted, decisions=self.decisions, settled=dict(self.settled), knowing=knowing)
        book = self.books[name].clone()                            # the result's own (A RESULT OWNS ITS BOOKS)
        if until is not None and self.halted is None and self.prev is not None and until > self.prev:
            try:
                book, assumed = M.advance(book, name, self.prev, until, M.Sessions(source, self.cal), self.mode, self.unclear, stats=res.settled)
                res.assumed += assumed
                e = source.ended(name)
                if e is not None and self.prev < e <= until:
                    book = M.life_end(book, name, e, source, self.cal)   # its life ended on the way: cash at its last close
            except M.Halt as ex:
                res.halted = {"at": self.prev, "why": str(ex)}
        res.book = book
        res.fills = book.fills
        return res


class _One(Strategy):
    """A rig wrapper: a one-name strategy speaking run_many's words (its book by name, its orders named)."""

    def __init__(self, inner, name):
        self.inner, self.name = inner, name
        self.size, self.before_close = inner.size, inner.before_close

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
            return Decision(place=(M.Order("BUY", "STP", hi, why="break", children=(M.Child("SELL", "STP", scale=1 - self.stop, why="stop"), M.Child("SELL", "STP", level=lo, why="floor"))),),
                            cancel=True, state=0)
        held = state + 1
        if held >= self.hold:
            return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="time"),), cancel=True, state=held)
        trail = max(book.avg * (1 - self.stop), v[-1]["c"] * (1 - 2 * self.stop))
        return Decision(place=(M.Order("SELL", "STP", trail, qty=book.pos, why="trail", oca="x"),), cancel=True, state=held)


class _Trail(Strategy):
    """A rig strategy over its names, deciding at each hour's end (a session holds many decisions): a name flat with nothing resting - a
    buy stop above the last hour's high with a trailing sale attached; held - after `hold` decisions a sale at the close in place of the
    trail; a buy stop not reached rests on."""
    size = "1h"

    def __init__(self, names, pct=0.004, hold=9):
        self.names, self.pct, self.hold = list(names), pct, hold

    def initial_state(self):
        return {}

    def decide(self, door, books, state):
        st, place, cancel = dict(state), [], {}
        for n in self.names:
            b = books[n]
            if b.pos == 0 and not b.orders:
                v = door.candles(n, self.size)
                if len(v):
                    place.append((n, M.Order("BUY", "STP", v.last()["h"] * 1.001, why="break", children=(M.Child("SELL", "TRAIL", pct=self.pct, why="trail"),))))
                st[n] = 0
            elif b.pos > 0:
                st[n] = st.get(n, 0) + 1
                if st[n] == self.hold:
                    cancel[n] = True
                    place.append((n, M.Order("SELL", "MOC", qty=b.pos, why="time")))
        return Decision(place=tuple(place), cancel=cancel or False, state=st)


def _rig_tape(cal, first, n, seed, gaps=False, step=0.0012):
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


def _rig_day(m):
    """A fill's session (its open, a moment) as the rig's day: the calendar's label of the day holding it."""
    return XT.label_at(XT.Calendar.xnys(), m)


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
    whole, fine = _rig_tape(cal, "2024-01-02", 60, 5)
    src = _src(whole, fine)
    dates = [r["date"] for r in whole]

    class LeakToday(Strategy):
        size = "1h"                                                  # decides at each hour's end inside the session

        def decide(self, door, book, state):
            door.candles("T", _DAY).at(XT.label_at(cal, door.now()))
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
            return Decision(place=(M.Order("BUY", "MOC", session=cal.open(day)),))

    msg = raises(lambda: run(CloseToday(), "T", src, cal), TL.IllegalOrder)
    chk("ILLEGAL: a buy at a day's close decided once its candle has ended (midnight) is refused - its cutoff passed at 15:50", msg is not None and "15:50" in msg, str(msg))

    class AtClose(Strategy):
        size = _DAY
        before_close = True

        def decide(self, door, book, state):
            now = door.now()
            today = XT.label_at(cal, now)
            if today == dates[3] and XT.wall(now)[-5:] == "15:49" and book.pos == 0:
                return Decision(place=(M.Order("BUY", "MOC", session=cal.open(today), why="at the close"),), state=state)
            return Decision(state=state)

    r5 = run(AtClose(), "T", src, cal)
    chk("a buy at the close decided a minute before the cutoff (15:49) on the prices known then is legal and fills at that day's closing auction",
        [(_rig_day(f["session"]), f["price"], f["res"]) for f in r5.fills] == [(dates[3], whole[3]["c"], "close")] and r5.halted is None, str(r5.fills[:1]))
    key = lambda r: [(_rig_day(f["session"]), f["side"], round(f["price"], 9), f["why"], f.get("assumed")) for f in r.fills]
    same = 0; n_f = 0; n_a = 0; first_bad = None
    for seed in (5, 6, 7, 8):
        dly, mns = _rig_tape(cal, "2024-01-02", 60, seed, gaps=True)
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
    inside = all(by[_rig_day(f["session"])]["l"] - 1e-9 <= f["price"] <= by[_rig_day(f["session"])]["h"] + 1e-9 for f in ra.fills)
    at_open = all(abs(f["price"] - by[_rig_day(f["session"])]["o"]) < 1e-9 for f in ra.fills if f["at_open"])
    chk("every fill lies inside its day's range; every fill at an open is that day's open", inside and at_open)
    at_level = [f for f in ra.fills if not f["at_open"] and f["res"] != "close"]
    nd, nm = ra.settled.get("coarse", 0), ra.settled.get("finest", 0)
    chk("every fill at a level inside a day is priced from that day's finest candles, never from a coarser one (%d fills); the stretches no order reached were settled by their candle (%d by a coarser candle, %d walked at the finest prices)" % (len(at_level), nd, nm),
        len(at_level) > 5 and not any(f["coarse"] for f in at_level) and nd > 0 and nm > 0)
    found = None
    for seed in range(5, 80):
        dly, mns = _rig_tape(cal, "2024-01-02", 60, seed, gaps=True)
        rn = run(_Breakout("T", stop=0.03), "T", _src(dly), cal)
        rm = run(_Breakout("T", stop=0.03), "T", _src(dly, mns), cal)
        halt_day = rn.halted and rn.halted["why"].split(":")[0].split()[-1]
        before = lambda r: [(_rig_day(f["session"]), f["side"], round(f["price"], 9), f["why"]) for f in r.fills if halt_day and _rig_day(f["session"]) < halt_day]
        if rn.halted and len(before(rn)) >= 1:
            found = (seed, rn, rm, halt_day, before(rn) == before(rm), len(before(rn)))
            break
    chk("NO DATA, NO RESULT: without its finest candles the run stops at the first day that needs them and names it (%s); every fill before that day is the run with them's own (%s fills, tape %s)" % (found and found[1].halted["why"], found and found[5], found and found[0]),
        found is not None and "no finer candles" in found[1].halted["why"] and found[4] and all(_rig_day(f["session"]) <= found[3] for f in found[1].fills))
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
                return Decision(place=(M.Order("BUY", "STP", 100.0, why="entry", children=(M.Child("SELL", "STP", scale=1.0, why="floor"),)),), cancel=True, state=k)
            if k == 2 and book.pos > 0:
                return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="out"),), cancel=True, state=k)
            if k == 4:
                return Decision(place=(M.Order("BUY", "MOO", why="again"),), cancel=True, state=k)
            if k == 5 and book.pos > 0:
                return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, why="done"),), cancel=True, state=k)
            return Decision(cancel=True, state=k)

    rs, rh = run(Floor(), "T", src2, cal), run(Floor(), "T", src2, cal, unclear="held")
    rx = run(Floor(), "T", src2, cal, unclear="halt")
    fk = lambda r: [(_rig_day(f["session"]), f["side"], f["price"], f["why"], f.get("assumed")) for f in r.fills]
    chk("THE SETTING 'stopped' in a run: the buy's candle cannot say whether its own-price stop fired - taken as fired (sold at 100 in it, labelled assumed, recorded once); the next trade is untouched",
        fk(rs) == [(D[1], "BUY", 100.0, "entry", None), (D[1], "SELL", 100.0, "floor", "stopped"), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rs.assumed) == 1 and rs.halted is None, str(fk(rs)))
    chk("THE SETTING 'held' in a run: the same candle taken as held - sold at the next close 101 instead; the choice recorded",
        fk(rh) == [(D[1], "BUY", 100.0, "entry", None), (D[2], "SELL", 101.0, "out", None), (D[4], "BUY", 101.0, "again", None), (D[5], "SELL", 102.0, "done", None)] and len(rh.assumed) == 1, str(fk(rh)))
    chk("THE SETTING 'halt' in a run: the run stops at that candle, names it, and reports nothing after", rx.halted is not None and "09:31" in rx.halted["why"] and all(_rig_day(f["session"]) < D[1] for f in rx.fills), str(rx.halted))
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
        mine = [(_rig_day(f["session"]), f["side"], f["price"], f["why"]) for f in ru.fills]
        truth = [(_rig_day(f["session"]), f["side"], f["price"], f["why"]) for f in full.fills if f["t_end"] <= X]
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
    # AN INSTRUMENT'S LIFE ENDS: CASH AT ITS LAST CLOSE: T lives through day 5 (its tape
    # ends there; its life's end the end of that trading day). Bought at day 1's open and held, a stop resting far below: closed at day
    # 5's close, why "ended", its orders gone - and the buy placed once flat at day 5's end gone as placed. Cut at day 3 the life is not
    # over: held. A sale at the close placed a minute before the cutoff on day 5 fills first (nothing left to close). Alive: held.
    lt = whole[:6]
    e5 = XT.stretch(cal, dates[5], dates[5])[1]

    class Hold(Strategy):
        size = _DAY

        def decide(self, door, book, state):
            if book.pos == 0 and not book.orders:
                return Decision(place=(M.Order("BUY", "MOO", qty=1.0, why="turn"),), state=state)
            if book.pos > 0 and not book.orders:
                return Decision(place=(M.Order("SELL", "STP", level=1.0, qty=book.pos, why="fixed"),), state=state)
            return Decision(state=state)

    class SellAtClose(Strategy):
        size = _DAY
        before_close = True

        def decide(self, door, book, state):
            now = door.now()
            today = XT.label_at(cal, now)
            if book.pos == 0 and not book.orders and today == dates[1]:
                return Decision(place=(M.Order("BUY", "MOC", session=cal.open(today), why="turn"),), state=state)
            if book.pos > 0 and today == dates[5]:
                return Decision(place=(M.Order("SELL", "MOC", qty=book.pos, session=cal.open(today), why="at the close"),), state=state)
            return Decision(state=state)

    life = lambda: TL.TapeSource({"T": [(_DAY, lt)]}, ended={"T": e5})
    fk5 = lambda r: [(_rig_day(f["session"]), f["side"], round(f["price"], 9), f["why"]) for f in r.fills]
    rL = run(Hold(), "T", life(), cal)
    chk("A LIFE ENDS: CASH AT ITS LAST CLOSE - bought at day 1's open, held with a stop resting far below; T's life ends with day 5: sold at day 5's close (filled at that close), why ended; its orders gone, the buy placed once flat at the end gone as placed",
        fk5(rL) == [(dates[1], "BUY", round(lt[1]["o"], 9), "turn"), (dates[5], "SELL", round(lt[5]["c"], 9), "ended")] and rL.fills[-1]["t"] == cal.close(dates[5])
        and rL.book.pos == 0 and rL.book.orders == [] and rL.halted is None and T.words("ended") == "life ended", (fk5(rL), rL.book.orders, rL.halted))
    rC = run(Hold(), "T", TL.Truncated(life(), cal, XT.stretch(cal, dates[3], dates[3])[1]), cal)
    chk("...the data cut at day 3: the life has not ended there - held, no sale",
        fk5(rC) == [(dates[1], "BUY", round(lt[1]["o"], 9), "turn")] and rC.book.pos == 1.0, fk5(rC))
    rS = run(SellAtClose(), "T", life(), cal)
    chk("...a sale at day 5's close placed a minute before its cutoff fills at that close first: the life's end finds nothing left to close",
        fk5(rS) == [(dates[1], "BUY", round(lt[1]["c"], 9), "turn"), (dates[5], "SELL", round(lt[5]["c"], 9), "at the close")] and rS.book.pos == 0, fk5(rS))
    rA = run(Hold(), "T", TL.TapeSource({"T": [(_DAY, lt)]}), cal)
    chk("...a name whose life has not ended keeps its position at its last candle",
        fk5(rA) == [(dates[1], "BUY", round(lt[1]["o"], 9), "turn")] and rA.book.pos == 1.0, fk5(rA))
    # A SESSION IS READ ONCE BY THE RUN THAT WALKS IT (2026-12-16): the walk's matcher.Sessions against a reader made fresh at every call
    # of the matcher (the levels of each session made anew, as before), counting the store's reads (matcher._day_cols: a record's day)
    import pickle
    walk_cls, day_cols = M.Sessions, M._day_cols

    class _Fresh(walk_cls):                                       # the fault put back: every call of the matcher reads its sessions anew
        def levels(self, name, k, op, cl):
            return M._Levels(self.src.records(name), k, XT.label_at(self.cal, op), op, cl)

    def walked(make, reader):
        """make() -> what a run says, as bytes, read through `reader`; and the store's reads it made [(record size, trading day)]."""
        reads = []

        def counted(rec, k, op, cl):
            reads.append((rec.size, k))
            return day_cols(rec, k, op, cl)
        M.Sessions, M._day_cols = reader, counted
        try:
            return make(), reads
        finally:
            M.Sessions, M._day_cols = walk_cls, day_cols
    many_b = lambda r_: pickle.dumps((r_.books, r_.fills, r_.assumed, r_.halted, r_.settled, r_.halts, r_.decisions))
    one_b = lambda r_: pickle.dumps((r_.book, r_.fills, r_.assumed, r_.halted, r_.settled, r_.decisions))
    MIN = XT.size_named(1, "minute")
    wU, fU = _rig_tape(cal, "2024-01-02", 60, 9, gaps=True)
    twoU = TL.TapeSource({"T": [(_DAY, whole), (MIN, list(fine))], "U": [(_DAY, wU), (MIN, list(fU))]})
    e12 = XT.stretch(cal, dates[11], dates[11])[1]
    dying = TL.TapeSource({"T": [(_DAY, whole[:12]), (MIN, [r_ for r_ in fine if r_["t"] < e12])]}, ended={"T": e12})
    stage_at = cal.close(dates[20])

    def continued(src_):
        """The run cut at the stage it crossed at day 20's close and continued from it on the same source."""
        got = []
        Run(_Trail(["T"]), ["T"], cal, one=False).go(src_, stages=([stage_at], lambda at, b: got.append(b)))
        r_ = Run.loads(got[0])
        r_.go(src_)
        return many_b(r_.result(src_))
    cases = {"trails and market-on-close, one name": lambda: many_b(run_many(_Trail(["T"]), ["T"], src, cal)),
             "trails and market-on-close, two names": lambda: many_b(run_many(_Trail(["T", "U"]), ["T", "U"], twoU, cal)),
             "stops and market-on-close (the breakout), one book": lambda: one_b(run(_Breakout("T", stop=0.004), "T", _src(*_rig_tape(cal, "2024-01-02", 60, 6, gaps=True)), cal)),
             "a missing finer record (Halt)": lambda: one_b(run(_Breakout("T", stop=0.03), "T", _src(_rig_tape(cal, "2024-01-02", 60, found[0], gaps=True)[0]), cal)),
             "a life ended inside the walk": lambda: many_b(run_many(_Trail(["T"], pct=0.5, hold=10 ** 6), ["T"], dying, cal)),
             "carried past the last decision (until)": lambda: one_b(run(_Breakout("T"), "T", TL.Truncated(src, cal, cal.close(dates[30])), cal, until=cal.close(dates[30]))),
             "cut and continued from a stage": lambda: continued(src)}
    same_b, n_walk, n_fresh, seen_b = [], 0, 0, {}
    for nm_, make in cases.items():
        (bw, rw), (bf, rf) = walked(make, walk_cls), walked(make, _Fresh)
        same_b.append(bw == bf)
        n_walk, n_fresh = n_walk + len(rw), n_fresh + len(rf)
        seen_b[nm_] = (bw == bf, len(rw), len(rf))
    halted_ = pickle.loads(walked(cases["a missing finer record (Halt)"], walk_cls)[0])[3]   # the breakout's tape without its finest candles (NO DATA, NO RESULT above)
    ended_ = pickle.loads(walked(cases["a life ended inside the walk"], walk_cls)[0])[1].get("T", [])
    chk("A SESSION IS READ ONCE, THE BOOKS UNCHANGED: over trailing stops, stops, market-on-close orders, a missing finer record (halted: %s), a life ended inside the walk (%s), one name and two, carried past the last decision, and a run cut and continued from a stage - each run's books, fills, assumptions and halts as bytes equal to a walk reading its sessions anew at every call (%d reads against %d)"
        % (halted_ is not None and "no finer candles" in halted_["why"], [f_["why"] for f_ in ended_][-1:], n_walk, n_fresh),
        all(same_b) and halted_ is not None and "no finer candles" in halted_["why"] and any(f_["why"] == "ended" for f_ in ended_), seen_b)
    _b, rd = walked(cases["trails and market-on-close, one name"], walk_cls)
    _b, rdf = walked(cases["trails and market-on-close, one name"], _Fresh)
    steps = len(rdf)
    chk("A SESSION HOLDING MANY DECISIONS IS READ ONCE PER RECORD OPENED: an hourly rule over 60 sessions with an order resting at every hour reads each record's day once (%d reads, %d distinct) - read anew at every call it was %d"
        % (len(rd), len(set(rd)), steps), len(rd) == len(set(rd)) and len(rd) > 50 and steps > 3 * len(rd), (len(rd), len(set(rd)), steps))
    held_ = []
    Run(_Trail(["T"]), ["T"], cal, one=False).go(src, stages=([cal.close(d_) for d_ in dates[5:50:5]], lambda at, b: held_.append(b)))
    refused_ = None
    try:
        pickle.dumps(M.Sessions(src, cal))
    except TypeError as ex:
        refused_ = str(ex)
    chk("THE READER IS IN NO STAGE: none of the %d stages crossed holds a walk's sessions or a session's levels, and a walk's sessions refuse to be pickled (%s)" % (len(held_), refused_),
        len(held_) >= 8 and not any(b"Sessions" in b_ or b"_Levels" in b_ for b_ in held_) and refused_ is not None, len(held_))
    # A STEP LOOKS AT THE CANDLES OF ITS STRETCH (2026-12-16, a step costs what moved in it): an hourly rule over a name whose sessions are
    # stored at the trading day, a quarter of an hour and the minute - every quarter a step reads (a scalar read of its start) is counted
    # against the quarters its stretch touches
    import bisect
    looked, touched, level_ = [0], [0], M._level

    class _Looked(np.ndarray):
        def __getitem__(self, j):
            if isinstance(j, (int, np.integer)):
                looked[0] += 1
            return np.ndarray.__getitem__(self, j)

    QTR = XT.size_named(15, "minute")
    starts_ = [r_["t"] for r_ in fine]
    qtrs = []
    for s_, e_ in XT.spans(cal, fine[0]["t"], fine[-1]["t"] + 1, QTR, TL.SESSION):
        g_ = fine[bisect.bisect_left(starts_, s_):bisect.bisect_left(starts_, e_)]
        if g_:
            qtrs.append({"t": s_, "o": g_[0]["o"], "h": max(m_["h"] for m_ in g_), "l": min(m_["l"] for m_ in g_), "c": g_[-1]["c"], "v": 100 * len(g_), "vw": g_[-1]["vw"]})
    three = TL.TapeSource({"T": [(_DAY, whole), (QTR, qtrs), (MIN, list(fine))]})

    def counted_q(rec, k, op, cl):
        got = day_cols(rec, k, op, cl)
        if rec.size == QTR:
            got["start"] = got["start"].view(_Looked)
        return got

    def level_q(b, name, levels, i, lo, hi, finest, mode, unclear, stats, cols=None):
        if levels.get(i).size == QTR:
            c_ = levels.day(i)
            touched[0] += int(np.count_nonzero((np.minimum(c_["end"], levels.cl) > lo) & (np.maximum(c_["start"], levels.op) < hi)))
        return level_(b, name, levels, i, lo, hi, finest, mode, unclear, stats, cols)
    M._day_cols, M._level = counted_q, level_q
    try:
        r3 = run_many(_Trail(["T"]), ["T"], three, cal)
    finally:
        M._day_cols, M._level = day_cols, level_
    q_fills = sum(1 for f_ in r3.fills.get("T", []) if f_["res"] == QTR)
    chk("A STEP LOOKS AT THE CANDLES OF ITS STRETCH: an hourly rule over a day, its quarters and its minutes (%d decisions, %d fills, %d at a quarter) looks at %d quarters, never more than the %d its steps' stretches touch - the first one a step touches found by its moment"
        % (r3.decisions, len(r3.fills.get("T", [])), q_fills, looked[0], touched[0]), 0 < looked[0] <= touched[0] and r3.decisions > 300 and r3.halted is None, (looked[0], touched[0]))
    # A STEP COPIES ONLY WHAT IT WRITES (2026-12-16): every step of the matcher over the cases above - the book it was handed as bytes
    # before and after, the copies made inside it, and whether it moved anything (a fill, or an order's key: its level, its peak)
    advance_, clone_ = M.advance, M.Book.clone
    copies, idle, wrote_handed, copied_idle = [0], [0], [], []

    def counted_clone(self):
        copies[0] += 1
        return clone_(self)

    def watched(book, *a, **k):
        before, n_f, key0, c0 = pickle.dumps(book), len(book.fills), book.key(), copies[0]
        got = advance_(book, *a, **k)
        if pickle.dumps(book) != before:
            wrote_handed.append(a[:3])
        if len(got[0].fills) == n_f and got[0].key() == key0:
            idle[0] += 1
            if copies[0] != c0 or got[0] is not book:
                copied_idle.append(a[:3])
        return got
    M.advance, M.Book.clone = watched, counted_clone
    try:
        for make in cases.values():
            make()
    finally:
        M.advance, M.Book.clone = advance_, clone_
    chk("A STEP COPIES ONLY WHAT IT WRITES: over the cases above, of the matcher's steps, %d moved nothing (no fill, no order's level or peak) - each returned the book it was handed with no copy made (%d did not); no step wrote into the book it was handed (%d did)"
        % (idle[0], len(copied_idle), len(wrote_handed)), idle[0] > 200 and not copied_idle and not wrote_handed, (copied_idle[:3], wrote_handed[:3]))

    class _Vandal(_Trail):                                        # writes into every book it is handed, then decides as _Trail
        def decide(self, door, books, state):
            got = _Trail.decide(self, door, books, state)
            for b in books.values():
                b.pos, b.avg, b.seq = b.pos + 5, 1.0, b.seq + 7
                b.fills.append({"t": 0, "side": "BUY", "qty": 5, "price": 1.0})
                for od in b.orders:
                    od.level, od.qty, od.peak = 1.0, 99.0, 1.0
                b.orders.append(M.Order("BUY", "MKT", qty=3.0, id=999))
            return got
    polite, vandal = many_b(run_many(_Trail(["T", "U"]), ["T", "U"], twoU, cal)), many_b(run_many(_Vandal(["T", "U"]), ["T", "U"], twoU, cal))
    # A BOOK'S FACTS MOVE AT A FILL, NEVER AT A DECISION (2026-12-16): an hourly strategy that asks its book's position and last closed
    # trade at every decision, the reads of the fills (trades.open_trade, trades.last_closed) counted
    open_, closed_, fills_read = T.open_trade, T.last_closed, [0]

    def read_open(fills, pos):
        fills_read[0] += 1
        return open_(fills, pos)

    def read_closed(fills, pos):
        fills_read[0] += 1
        return closed_(fills, pos)
    asked = []

    class _Asks(_Trail):
        def decide(self, door, books, state):
            for n, b in books.items():
                asked.append((n, len(b.fills), b.pos, M.position(b), M.last_closed(b)))
            return _Trail.decide(self, door, books, state)
    T.open_trade, T.last_closed = read_open, read_closed
    try:
        rA = run_many(_Asks(["T", "U"]), ["T", "U"], twoU, cal)
        kept_ = []
        Run(_Trail(["T"]), ["T"], cal, one=False).go(src, stages=([stage_at], lambda at, b: kept_.append(b)))
    finally:
        T.open_trade, T.last_closed = open_, closed_
    fresh_ = lambda b: (M._position(b.fills, b.pos), M._last_closed(b.fills, b.pos))
    told = all((p_, l_) == (M._position(M.Fills(list(rA.books[n].fills)[:k]), pos), M._last_closed(M.Fills(list(rA.books[n].fills)[:k]), pos)) for n, k, pos, p_, l_ in asked[::7])
    loaded = Run.loads(kept_[0]).books["T"] if kept_ else None
    no_stale = loaded is not None and loaded.fills._facts == {} and (M.position(loaded), M.last_closed(loaded)) == fresh_(loaded)
    a_, b_ = M.Book(), M.Book()                                   # two copies of one history, each a fill of its own; one folded
    base_ = M.Fills([{"t": 1, "side": "BUY", "qty": 1.0, "price": 10.0, "placed": 0}])
    a_.fills, b_.fills, a_.pos, b_.pos = base_.copy(), base_.copy(), 1.0, 1.0
    held_a = M.position(a_)
    a_.fills.append({"t": 2, "side": "SELL", "qty": 1.0, "price": 12.0, "placed": 1})
    a_.fills.fold()
    a_.pos = 0.0
    b_.fills.append({"t": 3, "side": "SELL", "qty": 1.0, "price": 8.0, "placed": 2})
    b_.pos = 0.0
    b_read = round(M.last_closed(b_)["result"], 9)
    b_.fills.fold()                                               # b_'s own fill folded too: a history of its own, never a_'s facts handed to it
    own_ = (held_a["entry"], M.position(a_), round(M.last_closed(a_)["result"], 9), b_read, round(M.last_closed(b_)["result"], 9))
    n_hist = sum(len(b.fills) for b in rA.books.values())
    chk("A BOOK'S FACTS MOVE AT A FILL, NEVER AT A DECISION: %d decisions asked their books' position and last closed trade %d times - the fills were read %d times (%d fills); each answer what the fills it was asked of say; a stage loaded holds no kept fact (%s); two copies of one history, each a fill of its own, each read their own (%s)"
        % (rA.decisions, len(asked) * 2, fills_read[0], n_hist, no_stale, own_),
        told and no_stale and 0 < fills_read[0] <= 2 * (n_hist + len(rA.books)) and len(asked) * 2 > 10 * fills_read[0] and own_ == (10.0, None, 0.2, -0.2, -0.2), (fills_read[0], n_hist, len(asked)))
    # A RESULT OWNS ITS BOOKS (2026-12-16): a result taken with an order resting and nothing moved, its book's bytes noted, the same run
    # continued over more data
    def owned(strat, one, until):
        cut_ = TL.Truncated(src, cal, stage_at)
        r_ = Run(strat, ["T"], cal, one=one)
        r_.go(cut_)
        res_ = r_.result(cut_, until=None if until is None else r_.prev + 1)
        bk = res_.book if one else res_.books["T"]
        before, still = pickle.dumps(bk), bool(bk.orders) and len(bk.fills) == len(r_.books["T"].fills)
        r_.go(src)
        return still and r_.decisions > 30, pickle.dumps(bk) == before
    class _ManyBreakout(Strategy):                                # the breakout spoken over a book per name: its orders replaced at every decision
        size = _DAY

        def __init__(self):
            self.one = _Breakout("T")

        def initial_state(self):
            return 0

        def decide(self, door, books, state):
            d = self.one.decide(door, books["T"] if "T" in books else M.Book(), state)
            return Decision(place=tuple(("T", od) for od in d.place), cancel=d.cancel, state=d.state)
    own_r = {(nm_, u_): owned(mk(), one_, u_) for nm_, mk, one_ in (("one name", lambda: _Breakout("T"), True), ("many", _ManyBreakout, False)) for u_ in (None, "until")}
    chk("A RESULT OWNS ITS BOOKS: a result taken with an order resting and nothing moved - one name and many, carried to a moment past the last decision and not - stands as bytes while the same run goes on over more data (%s)" % own_r,
        all(a_ and b_ for a_, b_ in own_r.values()), own_r)
    chk("A STRATEGY THAT WRITES INTO THE BOOK IT WAS HANDED CANNOT MOVE THE RUN'S OWN: one that moves every position, adds a fill and an order and moves every resting order's level, quantity and peak leaves the run's books, fills and assumptions as bytes equal to its polite twin's",
        polite == vandal)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
