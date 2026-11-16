# -*- coding: utf-8 -*-
"""THE LIST PROVIDER: a rule list's names as of a MOMENT, walk-forward by construction.

  {"rule": "beta", "universe": "sp500", "top": 15, "window": 252}

The universe's members at the moment (dataset_query.members as of it - a name that joined later is not there, a name that had left
is not there), and every member's beta over the last `window` candles of the book's size versus SPY, from candles ended by the moment
only (the same `beta:Nb` the chart's indicator computes). The top `top` by beta, highest first. Nothing after the moment is ever read:
`bars_of(ticker, at, size)` is the boundary, and the rig proves the provider never asks past it. A name counts only when it traded in
the pick candle - its last candle is the benchmark's last (2026-10-13, step 4c: the date it was keyed by is gone)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import indicators as I
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def _members_at(universe, at):
    import json
    import dataset_query as dq
    return list(json.loads(dq.members(universe, dq.FLOOR, int(at)))["names"])


def _bars_upto(ticker, at, size):
    """The name's candles of `size` ended by the moment `at` (nanoseconds): the settled read, never the feed."""
    import candles as _c
    return [b for b in _c.candles(ticker, size, None, int(at), forming=False) if b["tEnd"] * 1_000_000 <= int(at)]


def names_of(spec, at, size, members_of=None, bars_of=None, bench=None):
    """The list as of the moment `at` (nanoseconds): the members then ranked by beta (window candles of `size` vs SPY - `bench`, the
    security holding SPY today - candles ended by the moment), the top N."""
    if spec.get("rule") != "beta":
        raise ValueError("list rule %r: the provider knows beta" % spec.get("rule"))
    top, window = int(spec["top"]), int(spec.get("window", 252))
    members_of = members_of or _members_at
    bars_of = bars_of or _bars_upto
    if bench is None:
        import dataset_query as dq
        bench = dq.holder_of("SPY")
    spy = bars_of(bench, at, size)
    if not spy:
        return []
    spyc = {b["t"]: b["c"] for b in spy}
    last = spy[-1]["t"]                                             # the pick candle: the benchmark's last candle ended by the moment
    scored = []
    for tk in members_of(spec.get("universe", "sp500"), at):
        bars = bars_of(tk, at, size)
        if len(bars) < window + 8 or bars[-1]["t"] != last:
            continue
        beta = I._run("beta:%d" % window, [dict(b, bench_c=spyc.get(b["t"])) for b in bars])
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
    starts = [1_000_000_000 * k for k in range(336)]                  # 336 constructed candles, each a second long: their starts are the keys
    size = "1s"
    asked = []
    spy = [100.0 * math.exp(0.01 * math.sin(i / 3.0) + 0.0002 * i) for i in range(len(starts))]
    mult = {"A": 2.0, "B": 1.0, "C": 0.5, "D": -1.0, "E": 1.5}

    def bars(tk, at, sz):
        asked.append((tk, at, sz))
        n = sum(1 for s in starts if s + 1_000_000_000 <= at)      # the candles ended by the moment
        if tk == "SPY":
            return [{"t": starts[i], "c": spy[i]} for i in range(n)]
        px = [100.0]
        for i in range(1, len(starts)):
            px.append(px[-1] * (spy[i] / spy[i - 1]) ** mult[tk] * (1 + 0.0001 * ((i * 7919) % 13 - 6)))
        out = [{"t": starts[i], "c": px[i]} for i in range(n)]
        return out[:-40] if tk == "E" else out                                  # E's candles stop 40 before the moment: not tradable then

    def members(universe, at):
        return ["A", "B", "C", "D", "E"]
    at = starts[300] + 1_000_000_000
    got = names_of({"rule": "beta", "universe": "sp500", "top": 2, "window": 252}, at, size, members_of=members, bars_of=bars, bench="SPY")
    chk("the top 2 by beta 252 vs SPY: the 2x name, then the 1x name (the 0.5x and the inverse rank below; the name without a candle at the moment is out)", got == ["A", "B"], got)
    got3 = names_of({"rule": "beta", "universe": "sp500", "top": 4, "window": 252}, at, size, members_of=members, bars_of=bars, bench="SPY")
    chk("the order is by beta, highest first", got3 == ["A", "B", "C", "D"], got3)
    chk("walk-forward by construction: every candle request carried the moment as its boundary and the book's size", all(a_ == at and sz == size for _, a_, sz in asked) and len(asked) >= 6)
    try:
        names_of({"rule": "size", "top": 2}, at, size, members_of=members, bars_of=bars, bench="SPY"); chk("an unknown list rule is refused", False)
    except ValueError:
        chk("an unknown list rule is refused", True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
