"""NET-FLOW FOLLOW ON THE ENGINE (2026-10-03, engine step 5 - the Strategy pane's strategy of that name, the same definition; at any
candle size since 2026-10-13, step 4c): at each candle's end, every S&P 500 member's net money flow over the last W candles - each
candle's money flow (indicators.flow_of, the one definition since 2026-11-02 - the treemap's net flow and the chart's line: its dollar
volume at its VWAP counted as inflow or outflow by where the close sits in the candle's range; a candle with no range counts nothing,
nor one without its parts), the candles it was not a member
counting nothing - and the member with the biggest net inflow is held, when that inflow is larger than the biggest outflow of any
member; otherwise cash. A member counts in a candle it has one. Decided at the candle's end, traded at the next open; the matcher fills
it (simulate.run_many). The candles come through the door, one closed candle at a time; the membership is the set's own (world.members_of:
the index's list and the floor are facts of the trading day the candle lies in).

  membership(kind)             a function moment -> the set's members then, in the dataset's record order (a tie goes to the first);
                               `.names` every id ever in the set
  NetFlow(W, members, size)    the strategy: W candles of `size`
  run_netflow(W, source, cal, members, size, end, progress)   one run: a simulate.ManyResult

Run: python netflow_strategy.py"""
import sys
from collections import deque

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import indicators as I
import matcher as M
import simulate as S


def membership(kind="sp500"):
    """See the module head: the kept membership (world.members_of) read at the trading day a moment lies in."""
    import dataset_query as dq
    import world as _world
    ds = dq._load()
    starts = ds["matrix"]["starts"]
    inside = _world.members_of(ds, kind, dq.FLOOR)
    ids = [m["t"] for m in ds["recs"]]

    def at(t):
        k = int(np.searchsorted(starts, int(t), side="right")) - 1
        if k < 0:
            return []
        k = min(k, inside.shape[1] - 1)
        return [ids[i] for i in np.flatnonzero(inside[:, k])]
    at.names = [ids[i] for i in np.flatnonzero(inside.any(axis=1))]
    at.first = int(starts[0])                                      # the moment the kept data begins (ns): a run over the history starts there
    return at


class NetFlow(S.Strategy):
    """See the module head. members: a function moment -> [ticker, ...]; size: the candles it decides at the ends of."""

    def __init__(self, W, members, size):
        if int(W) < 1:
            raise ValueError("the window is at least one candle: %r" % W)
        self.W, self.members, self.size = int(W), members, size

    def initial_state(self):
        self._win = {}                                          # ticker -> deque of (candle count, flow) inside the window, and its sum
        self._sum = {}
        self._k = -1                                            # the candles decided at so far
        return None

    def decide(self, door, books, state):
        now = door.now()
        self._k += 1
        k = self._k
        eligible = []
        for tk in self.members(now - 1):                        # the set's members in the trading day the candle just ended lies in
            v = door.candles(tk, self.size)
            if not len(v):
                continue
            c = v.last()
            if c["t_end"] != now or c.get("c") is None:          # the candle that just ended, with a close
                continue
            q = self._win.setdefault(tk, deque())
            f = I.flow_of(c)                                    # THE ONE MONEY FLOW (indicators.flow_of, 2026-11-02): the treemap's net flow and the chart's line
            f = 0.0 if f is None else f                         # a candle without its parts counts nothing in the window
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


def run_netflow(W, source, cal=None, members=None, size=None, end=None, progress=None):
    """Net-flow follow over the set's members at candles of `size`: a simulate.ManyResult."""
    if size is None:
        raise ValueError("net-flow follow runs at a candle size: size=<size>")
    members = members if members is not None else membership()
    return S.run_many(NetFlow(W, members, size), list(members.names), source, cal, end=end, progress=progress)


def _selftest():
    import exchange_time as XT
    import timeline as TL
    fails = []

    def chk(nm, cond, note=""):
        if not cond:
            fails.append(nm)
        print(("PASS " if cond else "FAIL "), nm, note)
    cal = XT.Calendar.xnys()
    size = XT.size_named(1, "day")
    k0 = cal.index("2025-03-03")
    dd = cal.dates[k0:k0 + 6]
    C = lambda c, v, o: {"o": o, "h": 11.0, "l": 9.0, "c": c, "v": v, "vw": c}   # close 11 = all inflow, 9 = all outflow, 10 = none (the VWAP at the close: dollars = v x c)
    tape = {"A": [C(11, 100, 9.5), C(11, 100, 9.6), C(9, 100, 9.7), C(10, 100, 9.8), C(11, 1000, 9.9), C(10, 100, 10.1)],
            "B": [C(11, 50, 10.5), C(11, 200, 10.6), C(11, 200, 10.7), C(11, 200, 10.8), C(9, 500, 10.9), C(10, 100, 10.2)],
            "C": [C(9, 400, 9.1), C(10, 100, 9.2), C(10, 100, 9.3), C(10, 100, 9.4), C(9, 10000, 9.5), C(10, 100, 9.6)]}
    src = TL.TapeSource({tk: [(size, [dict(b, date=d) for b, d in zip(bars, dd)])] for tk, bars in tape.items()})
    mem = {d: ["A", "B", "C"] for d in dd}
    mem[dd[4]] = ["A", "B"]                                     # C is not a member on day 4: its outflow that day does not count

    def members(t):                                             # the rig's membership: by the session holding the moment
        got = XT.parts_at(cal, int(t))
        return mem.get(XT.wall(got[0])[:10], []) if got else []
    members.names = ["A", "B", "C"]
    chk("a candle's flow: all inflow at the high, all outflow at the low, none in the middle or without a range",
        I.flow_of(C(11, 100, 0)) == 1100 and I.flow_of(C(9, 100, 0)) == -900 and I.flow_of(C(10, 100, 0)) == 0 and I.flow_of({"h": 10, "l": 10, "c": 10, "v": 5, "vw": 10}) == 0)
    r = run_netflow(2, src, cal, members=members, size=size)
    seq = sorted([(f["t"], tk, f["side"], f["price"]) for tk, fs in r.fills.items() for f in fs])
    want = [(cal.open(dd[3]), "B", "BUY", 10.8), (cal.open(dd[5]), "A", "BUY", 10.1), (cal.open(dd[5]), "B", "SELL", 10.2)]
    chk("two candles of flow: candle 1 B leads 2,750 but C's outflow 3,600 is bigger - cash; candle 2 B leads 4,400 against no outflow - bought at candle 3's open; "
        "candle 4 A leads 11,000 against B's 2,300 out (C's 90,000 out does not count: not a member) - A at candle 5's open, B sold there",
        seq == want and r.halted is None, str(seq))
    bad = False
    try:
        run_netflow(2, src, cal, members=members)
    except ValueError:
        bad = True
    chk("a run without a candle size is refused", bad)
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
