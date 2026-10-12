# -*- coding: utf-8 -*-
"""THE LIST PROVIDER: a rule list's names as of a pick date, walk-forward by construction.

  {"rule": "beta", "universe": "sp500", "top": 15, "window": 252}

The universe's membership ON the pick date (the dataset's umask at that day - a name that joined later is not there, a name that
had left is not there), and every member's beta over the last `window` sessions versus SPY from bars up to that date only (the
same `beta:Nb` the chart's indicator and the beta study compute). The top `top` by beta, highest first. Nothing after the pick
date is ever read: `bars_of(ticker, t)` is the boundary, and the rig proves the provider never asks past it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import indicators as I



def _ended(t):
    """The moment the exchange date t ends (nanoseconds): the one door where the pick date becomes time."""
    import candles as _c
    import exchange_time as XT
    return XT.stretch(_c._cal(), None, t)[1]


def _members_asof(universe, t):
    import json
    import dataset_query as dq
    return list(json.loads(dq.members(universe, dq.FLOOR, _ended(t)))["names"])


def _bars_upto(ticker, t):
    import candles as _c
    return [b for b in _c.candles(ticker, "1D", None, _ended(t), forming=False) if b.get("date") <= t]


def names_of(spec, t, members_of=None, bars_of=None, bench=None):
    """The list as of exchange date t: the members on t ranked by beta (window sessions vs SPY - `bench`, the security holding SPY
    today - bars up to t), the top N."""
    if spec.get("rule") != "beta":
        raise ValueError("list rule %r: the provider knows beta" % spec.get("rule"))
    top, window = int(spec["top"]), int(spec.get("window", 252))
    members_of = members_of or _members_asof
    bars_of = bars_of or _bars_upto
    if bench is None:
        import dataset_query as dq
        bench = dq.holder_of("SPY")
    spy = bars_of(bench, t)
    spyc = {b["date"]: b["c"] for b in spy}
    scored = []
    for tk in members_of(spec.get("universe", "sp500"), t):
        bars = bars_of(tk, t)
        if len(bars) < window + 8 or bars[-1].get("date") != t:
            continue
        beta = I._run("beta:%d" % window, [dict(b, bench_c=spyc.get(b["date"])) for b in bars])
        if beta[-1] is None:
            continue
        scored.append((beta[-1], tk))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [tk for _, tk in scored[:top]]


def _selftest():
    import math
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    days = ["2025-%02d-%02d" % (m, d) for m in range(1, 13) for d in range(1, 29)]   # 336 constructed sessions
    asked = []
    spy = [100.0 * math.exp(0.01 * math.sin(i / 3.0) + 0.0002 * i) for i in range(len(days))]
    mult = {"A": 2.0, "B": 1.0, "C": 0.5, "D": -1.0, "E": 1.5}

    def bars(tk, t):
        asked.append((tk, t))
        n = days.index(t) + 1
        if tk == "SPY":
            return [{"date": days[i], "c": spy[i]} for i in range(n)]
        px = [100.0]
        for i in range(1, len(days)):
            px.append(px[-1] * (spy[i] / spy[i - 1]) ** mult[tk] * (1 + 0.0001 * ((i * 7919) % 13 - 6)))
        out = [{"date": days[i], "c": px[i]} for i in range(n)]
        return out[:-40] if tk == "E" else out                                  # E's bars stop 40 sessions before t: not tradable on t

    def members(universe, t):
        return ["A", "B", "C", "D", "E"]
    t = days[300]
    got = names_of({"rule": "beta", "universe": "sp500", "top": 2, "window": 252}, t, members_of=members, bars_of=bars, bench="SPY")
    chk("the top 2 by beta 252 vs SPY: the 2x name, then the 1x name (the 0.5x and the inverse rank below; the name without a bar on t is out)", got == ["A", "B"], got)
    got3 = names_of({"rule": "beta", "universe": "sp500", "top": 4, "window": 252}, t, members_of=members, bars_of=bars, bench="SPY")
    chk("the order is by beta, highest first", got3 == ["A", "B", "C", "D"], got3)
    chk("walk-forward by construction: every bar request carried the pick date as its boundary", all(tt == t for _, tt in asked) and len(asked) >= 6)
    try:
        names_of({"rule": "size", "top": 2}, t, members_of=members, bars_of=bars, bench="SPY"); chk("an unknown list rule is refused", False)
    except ValueError:
        chk("an unknown list rule is refused", True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
