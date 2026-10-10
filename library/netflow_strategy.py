"""NET-FLOW FOLLOW ON THE ENGINE (2026-10-03, engine step 5 - the Strategy pane's strategy of that name, the same definition): at each
close, every S&P 500 member's net money flow over the last W sessions - each session's dollar volume (close x volume) counted as inflow
or outflow by where the close sits in the day's range (the money flow multiplier: ((close - low) - (high - close)) / (high - low); a
session with no range counts nothing), the sessions it was not a member counting nothing - and the member with the biggest net inflow
is held, when that inflow is larger than the biggest outflow of any member; otherwise cash. A member counts on a day it has a candle.
Decided at the close, traded at the next open; the matcher fills it (simulate.run_many). The candles come through the door, one closed
candle at a time; the membership is the index's own on each day (dataset_query.umask, the one place it is decided).

  members_by_date(kind)      {date: [ticker, ...]}, each day's members in the dataset's order (a tie goes to the first)
  NetFlow(W, members, first) the strategy (first: the first date of the history, from which W sessions are counted)
  run_netflow(W, ...)        one run: a simulate.ManyResult

Run: python netflow_strategy.py"""
import sys
from collections import deque

import exchange_time as XT
import matcher as M
import simulate as S


def members_by_date(kind="sp500"):
    """Each session's members, in the dataset's record order."""
    import dataset_query as dq
    ds = dq._load()
    out = {}
    for m in ds["recs"]:
        mask = dq.umask(ds, m, kind, dq.FLOOR)
        for j in mask.nonzero()[0]:
            out.setdefault(ds["dates"][m["first"] + int(j)], []).append(m["t"])
    return out


def flow(c):
    """A session's money flow in dollars: the multiplier x volume x close; nothing without a range or a value."""
    h, l, cl, v = c.get("h"), c.get("l"), c.get("c"), c.get("v")
    if h is None or l is None or cl is None or v is None or not h > l:
        return 0.0
    return ((cl - l) - (h - cl)) / (h - l) * v * cl


class NetFlow(S.Strategy):
    """See the module head. members: {date: [ticker, ...]}; dates: the history's sessions in order (the window and the warm-up count them)."""

    size = XT.size_named(1, "day")                              # a session's flow: it decides on the trading day's candles

    def __init__(self, W, members, dates):
        if int(W) < 1:
            raise ValueError("the window is at least one session: %r" % W)
        self.W, self.members = int(W), members
        self.k_of = {d: k for k, d in enumerate(dates)}

    def initial_state(self):
        self._win = {}                                          # ticker -> deque of (session index, flow) inside the window, and its sum
        self._sum = {}
        return None

    def decide(self, door, books, state):
        cal = door.calendar()
        d = cal.dates[cal.last_opened(door.now())]
        k = self.k_of.get(d)
        if k is None:
            return S.Decision(state=state)
        eligible = []
        for tk in self.members.get(d, ()):
            v = door.candles(tk, self.size)
            if not len(v):
                continue
            c = v.last()
            if c["date"] != d or c.get("c") is None:
                continue
            q = self._win.setdefault(tk, deque())
            f = flow(c)
            q.append((k, f))
            self._sum[tk] = self._sum.get(tk, 0.0) + f
            while q and q[0][0] <= k - self.W:
                self._sum[tk] -= q.popleft()[1]
            eligible.append(tk)
        want = None
        if k >= self.W - 1 and eligible:
            g, G, R = None, None, None
            for tk in eligible:
                nf = self._sum[tk]
                if G is None or nf > G:
                    g, G = tk, nf
                if R is None or nf < R:
                    R = nf
            if G > abs(R):
                want = g
        held = [tk for tk, b in books.items() if b.pos > 1e-12]
        place = []
        for tk in held:
            if tk != want:
                place.append((tk, M.Order("SELL", "MOO", qty=books[tk].pos, why="signal")))
        if want is not None and want not in held:
            place.append((want, M.Order("BUY", "MOO", qty=1.0, why="entry")))
        return S.Decision(place=tuple(place), cancel=True, state=state)


def run_netflow(W, source, cal=None, members=None, dates=None, start=None, end=None, progress=None):
    """Net-flow follow over the index's members: a simulate.ManyResult."""
    import dataset_query as dq
    members = members if members is not None else members_by_date()
    dates = dates if dates is not None else dq._load()["dates"]
    names = sorted({tk for lst in members.values() for tk in lst})
    return S.run_many(NetFlow(W, members, dates), names, source, cal, start=start, end=end, progress=progress)


def _selftest():
    import exchange_time as XT
    import timeline as TL
    fails = []

    def chk(nm, cond, note=""):
        if not cond:
            fails.append(nm)
        print(("PASS " if cond else "FAIL "), nm, note)
    cal = XT.Calendar.xnys()
    k0 = cal.index("2025-03-03")
    dd = cal.dates[k0:k0 + 6]
    C = lambda c, v, o: {"o": o, "h": 11.0, "l": 9.0, "c": c, "v": v}       # close 11 = all inflow, 9 = all outflow, 10 = none
    tape = {"A": [C(11, 100, 9.5), C(11, 100, 9.6), C(9, 100, 9.7), C(10, 100, 9.8), C(11, 1000, 9.9), C(10, 100, 10.1)],
            "B": [C(11, 50, 10.5), C(11, 200, 10.6), C(11, 200, 10.7), C(11, 200, 10.8), C(9, 500, 10.9), C(10, 100, 10.2)],
            "C": [C(9, 400, 9.1), C(10, 100, 9.2), C(10, 100, 9.3), C(10, 100, 9.4), C(9, 10000, 9.5), C(10, 100, 9.6)]}
    src = TL.TapeSource({tk: [(NetFlow.size, [dict(b, date=d) for b, d in zip(bars, dd)])] for tk, bars in tape.items()})
    mem = {d: ["A", "B", "C"] for d in dd}
    mem[dd[4]] = ["A", "B"]                                     # C is not a member on day 4: its outflow that day does not count
    chk("a session's flow: all inflow at the high, all outflow at the low, none in the middle or without a range",
        flow(C(11, 100, 0)) == 1100 and flow(C(9, 100, 0)) == -900 and flow(C(10, 100, 0)) == 0 and flow({"h": 10, "l": 10, "c": 10, "v": 5}) == 0)
    r = run_netflow(2, src, cal, members=mem, dates=dd)
    seq = sorted([(f["t"], tk, f["side"], f["price"]) for tk, fs in r.fills.items() for f in fs])
    want = [(cal.open(dd[3]), "B", "BUY", 10.8), (cal.open(dd[5]), "A", "BUY", 10.1), (cal.open(dd[5]), "B", "SELL", 10.2)]
    chk("two sessions of flow: day 1 B leads 2,750 but C's outflow 3,600 is bigger - cash; day 2 B leads 4,400 against no outflow - bought at day 3's open; "
        "day 4 A leads 11,000 against B's 2,300 out (C's 90,000 out does not count: not a member) - A at day 5's open, B sold there",
        seq == want and r.halted is None, str(seq))
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
