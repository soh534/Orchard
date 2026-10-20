"""BREADTH - A UNIVERSE'S LINE (2026-10-20): at each candle of a size, the share of a universe's members AS THEY STOOD at that
candle's trading day whose close is above their own SMA n of that size's candles - each member on its own candles, the one rule at every
candle size (a 1-hour chart reads each member's 1-hour candles and SMA n of them; a 1-day chart its 1-day candles). The universes are the
treemap's own (dataset_query.umask: sp500, sp500macro, expanded, world) and their membership per trading day is the one fact
(world.members_of) - a name counts on a day it was in the set, never on a day it was not (a member listed later, one dropped since).

  THE SPEC: 'breadth:50~usp500' - the share above its own SMA 50, of the sp500 universe; '~s/<size>' after it names the candles as any
  source does ('breadth:50~usp500~s/1D'). It is a line a rule reads (its own kind of number, 0..1), drawn in its own pane, and any
  one-series indicator can be of it (sma:20(breadth:50~usp500)).
  THE VALUE at a candle: over the members of the universe on the candle's trading day that have SMA n (n of their own candles of the
  size, the newest the candle itself), the share whose close is above it; NaN where fewer than two have one. A member's missing candle
  (it did not trade that candle) breaks its average for n candles - it is not counted meanwhile.

  columns(spec, size, t0, t1, parts) -> {start, end, c (the share alone)}      records(spec) -> the engine's records (candles.LineRecord)
  split(spec) -> (n, kind) or None (not a breadth spec)      KINDS - the universes a breadth may be of

Run: python breadth.py (rigs on a matrix built in memory)."""
import re
import sys

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import world as W

KINDS = ("sp500", "sp500macro", "expanded", "world")
SIZES = ("1m", "5m", "15m", "1h", "2h", "4h", "1D", "1W", "1M")   # the candle sizes the chart offers: a record of the line for each (the door reads the one a rule names)
MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix)
_SPEC = re.compile(r"^breadth:([1-9][0-9]*)~u([a-z0-9]+)$")
NAME = "breadth"


def split(spec):
    """(n, kind) of a breadth spec - 'breadth:50~usp500' -> (50, 'sp500') - or None when the spec is not one. A universe the treemap does
    not have is refused by name."""
    if not isinstance(spec, str):
        return None
    m = _SPEC.match(spec)
    if not m:
        return None
    n, kind = int(m.group(1)), m.group(2)
    if kind not in KINDS:
        raise ValueError("breadth is of a universe the treemap has (%s): %r" % (", ".join(KINDS), kind))
    return n, kind


def is_spec(spec):
    return isinstance(spec, str) and spec.startswith(NAME + ":") and _SPEC.match(spec) is not None


def _share(closes, member, n):
    """The share per slot: closes (names x slots, NaN none), member (names x slots), n."""
    names, m = closes.shape
    out = np.full(m, np.nan)
    if m == 0 or names == 0:
        return out
    ok = ~np.isnan(closes)
    x = np.where(ok, closes, 0.0)
    cs = np.cumsum(np.concatenate([np.zeros((names, 1)), x], axis=1), axis=1)            # sums of closes
    ck = np.cumsum(np.concatenate([np.zeros((names, 1), dtype=np.int64), ok.astype(np.int64)], axis=1), axis=1)   # counts of known closes
    if m >= n:
        s = cs[:, n:] - cs[:, :-n]
        k = ck[:, n:] - ck[:, :-n]
        has = k == n                                                                      # n known closes in the last n candles: the average exists
        sma = np.where(has, s / n, np.nan)
        cl = closes[:, n - 1:]
        mem = member[:, n - 1:]
        counted = has & mem & ~np.isnan(cl)
        above = counted & (cl > sma)
        cnt = counted.sum(axis=0)
        out[n - 1:] = np.where(cnt >= 2, above.sum(axis=0) / np.maximum(cnt, 1), np.nan)
    return out


def columns(spec, size, t0=None, t1=None, parts=_c.SESSION, matrix=None):
    """THE LINE'S CANDLES OF `size` OVER [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the share alone (o h l v vw NaN,
    n 0). The members' candles come from the world's matrix of the universe at `size` (world.matrix - the kept cube for its size, built
    through the accessor for another, kept in memory), read from n candles before t0 so the first candle asked has its averages."""
    n, kind = split(spec)
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = (lambda s: now if s is None else max(now, int(s[1])))(XT.span(cal, now, size))
    b = reach if t1 is None else min(int(t1), reach)
    ds = dq._load()
    mx = ds["matrix"]
    first = int(mx["starts"][0])
    lo = first if t0 is None else max(int(t0), first)
    if lo >= b:
        return _closes_only(np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0))
    a = max(first, int(XT.back(cal, lo, n + 1, size)))
    M = (matrix or MATRIX or W.matrix)(kind, dq.FLOOR, size, a, b, parts)
    closes = np.asarray(M.vals("c", 0, M.m, masked=False), dtype=np.float64)
    member = np.asarray(M.member, dtype=bool)
    share = _share(closes, member, n)
    starts, ends = np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64)
    show = (starts >= lo) & (starts < (b if t1 is None else int(t1))) & ~np.isnan(share)
    return _closes_only(starts[show], ends[show], share[show])


def _closes_only(starts, ends, c):
    k = len(starts)
    nan = np.full(k, np.nan)
    return {"start": np.asarray(starts, dtype=np.int64), "end": np.asarray(ends, dtype=np.int64), "o": nan.copy(), "h": nan.copy(), "l": nan.copy(),
            "c": np.asarray(c, dtype=np.float64), "v": nan.copy(), "vw": nan.copy(), "n": np.zeros(k)}


def candles(spec, size, t0=None, t1=None, eth="0"):
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(spec, size, t0, t1, parts))


def records(spec):
    """THE ENGINE'S RECORDS OF THE LINE: one per candle size the app has (candles.LineRecord, worked out for the trading days asked, from the
    universe's own matrix at that size), EACH EXACT TO ITS SIZE (candles.serves: the share at a size is not made of the share at a finer
    one) - the door reads the record of the size a rule names and no other; the files are the world's own."""
    split(spec)
    cal = XT.Calendar.xnys()
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    make = lambda size: (lambda t0, t1: columns(spec, size, t0, t1, _c.SESSION))
    return [_c.LineRecord(size, make(size), cal, first, lambda: set(), exact=True) for size in reversed(SIZES)]   # each exact to its size, the largest first


def _selftest():
    """The share by hand on a matrix built in memory: three members at 1-day candles over seven slots, SMA 2; one member joins the set on
    the fourth day and one leaves on the sixth; one member misses a candle (its average breaks for two); fewer than two with an average = NaN;
    the spec grammar and its refusals."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    chk("the grammar: breadth:50~usp500 -> (50, sp500); not a breadth spec -> None (a source tag after it is split off by its reader first)",
        split("breadth:50~usp500") == (50, "sp500") and split("sma:50") is None and split("breadth:50~usp500~s/1D") is None)
    bad = None
    try:
        split("breadth:50~uabc")
    except ValueError as ex:
        bad = str(ex)
    chk("a universe the treemap does not have is refused by name", bad is not None and "universe" in bad, bad)
    C = np.array([[10, 11, 12, 13, 14, 15, 16],      # A: rising: above its SMA 2 from slot 1 on
                  [20, 19, 18, 17, 16, 15, 14],      # B: falling: below from slot 1 on
                  [30, 30, np.nan, 31, 32, 33, 34]], dtype=float)   # C: missing slot 2: no average at slots 2, 3; above from slot 4
    member = np.array([[1, 1, 1, 1, 1, 1, 1],
                       [0, 0, 0, 1, 1, 0, 0],        # B joins at slot 3, leaves after slot 4
                       [1, 1, 1, 1, 1, 1, 1]], dtype=bool)
    got = _share(C, member, 2)
    # slot 0: no averages (NaN); slot 1: A above, C flat (30 vs 30: not above) -> 2 counted, 1 above = 0.5; slot 2: C missing -> only A -> fewer than two -> NaN
    # slot 3: A above, B (member) below, C no average yet (slot 2 missing) -> 2 counted, 1 above = 0.5; slot 4: A, B below, C above -> 2 of 3; slot 5: B out -> A, C -> 1.0; slot 6: 1.0
    want = [np.nan, 0.5, np.nan, 0.5, 2 / 3, 1.0, 1.0]
    same = all((np.isnan(g) and np.isnan(w)) or (not np.isnan(g) and not np.isnan(w) and abs(g - w) < 1e-12) for g, w in zip(got, want))
    chk("THE SHARE BY HAND: SMA 2 over three members - a member counts only on days it is in the set, only once it has its average, a missed candle breaks its average for n candles, fewer than two with one = none",
        same, got.tolist())
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
