"""BREADTH - A UNIVERSE'S LINE (2026-10-20): at each candle of a size, the share of a universe's members AS THEY STOOD at that
candle's trading day whose close is above their own SMA n of that size's candles - each member on its own candles, the one rule at every
candle size (a 1-hour chart reads each member's 1-hour candles and SMA n of them; a 1-day chart its 1-day candles). The universes are the
treemap's own (dataset_query.umask: sp500, sp500macro, expanded, world) and their membership per trading day is the one fact
(world.members_of) - a name counts on a day it was in the set, never on a day it was not (a member listed later, one dropped since).

  THE SPEC: 'breadth:50~usp500' - the share above its own SMA 50, of the sp500 universe; '~s/<size>' after it names the candles as any
  source does ('breadth:50~usp500~s/1D'). It is a line a rule reads (its own kind of number, 0..1), drawn in its own pane, and any
  one-series indicator can be of it (sma:20(breadth:50~usp500)).
  THE VALUE at a candle: over the members of the universe on the candle's trading day that have SMA n (n of their own candles of the
  size, the newest the candle itself), the share whose close is above it; NaN where fewer than two have one. THE FULL COUNT: a slot
  where a member did not trade is not a candle - it has no value there and is in neither the count nor the total; its SMA n is the
  mean of its last n candles that traded (facts.table, the one stepping, owns and proves that).

  columns(spec, size, t0, t1, parts) -> {start, end, c (the share alone)}      records(spec) -> the engine's records (candles.LineRecord)
  split(spec) -> (n, kind) or None (not a breadth spec)      KINDS - the universes a breadth may be of

Run: python breadth.py (rigs on a matrix built in memory)."""
import functools
import re
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
from memo import Memo

KINDS = ("sp500", "sp500macro", "expanded", "world", "sectorfunds")
MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix)
_SPEC = re.compile(r"^breadth:([1-9][0-9]*)~u([a-z0-9]+)$")
NAME = "breadth"
_LINES = Memo(8)                                   # (spec, the close table's key, the average's) -> the line over the whole history (_line; memo.py: the request threads share it)
PARAMS = [("candles", 50, 2)]                      # ITS NUMBER: what it means, its usual value, its least (2026-11-03, as indicators.PARAMS): a close against its own SMA of one candle is against itself


@functools.lru_cache(maxsize=None)
def split(spec):
    """(n, kind) of a breadth spec - 'breadth:50~usp500' -> (50, 'sp500') - or None when the spec is not one. A universe the treemap does
    not have is refused by name. A pure reading of the string, memoized (2026-10-24)."""
    if not isinstance(spec, str):
        return None
    m = _SPEC.match(spec)
    if not m:
        return None
    n, kind = int(m.group(1)), m.group(2)
    if n < PARAMS[0][2]:
        raise ValueError("breadth: its %s is at least %s, not %s" % (PARAMS[0][0], PARAMS[0][2], n))
    if kind not in KINDS:
        raise ValueError("breadth is of a universe the treemap has (%s): %r" % (", ".join(KINDS), kind))
    return n, kind


def is_spec(spec):
    return isinstance(spec, str) and spec.startswith(NAME + ":") and _SPEC.match(spec) is not None


def share(close, avg, member):
    """The share of the set's members whose close is above their own average at each slot - over the members on the day with both values;
    NaN where fewer than two have them (name x slot in, slot out)."""
    import world as _w
    ok = _w.counted(member, close) & ~np.isnan(avg)                    # in the set with a candle (world.counted), its own average made
    cnt = ok.sum(axis=0)
    above = (ok & (close > avg)).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(cnt >= 2, above / np.maximum(cnt, 1), np.nan)
    return out


def _line(spec, size, parts, matrix):
    """THE LINE OVER THE WHOLE HISTORY: (the share at every slot, the slots' starts, their ends), once per the two tables it reads - kept
    by their own keys (facts.table: the reply their later candles were read from), as rank.table keeps its places."""
    import facts as _f
    n, kind = split(spec)
    Tc = _f.table("close", kind, size, parts, matrix or MATRIX)            # ONE DEFINITION (2026-10-21): each member's close and SMA n are the language's own tables
    Ta = _f.table("sma:%d" % n, kind, size, parts, matrix or MATRIX)
    key = (spec, Tc["key"], Ta["key"])
    hit = _LINES.get(key)
    if hit is None:
        hit = _LINES.put(key, (share(Tc["vals"], Ta["vals"], Tc["member"]), Tc["starts"], Tc["ends"]))
    return hit


def columns(spec, size, t0=None, t1=None, parts=_c.SESSION, matrix=None):
    """THE LINE'S CANDLES OF `size` OVER [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the share alone (o h l v vw NaN,
    n 0). The members' candles come from the world's matrix of the universe at `size` (world.matrix - the kept cube for its size, built
    through the accessor for another, kept in memory), read from n candles before t0 so the first candle asked has its averages."""
    sh, starts, ends = _line(spec, size, parts, matrix)
    show = ~np.isnan(sh)
    if t0 is not None:
        show &= starts >= int(t0)
    if t1 is not None:
        show &= starts < int(t1)
    return _closes_only(starts[show], ends[show], sh[show])


def _closes_only(starts, ends, c):
    k = len(starts)
    nan = np.full(k, np.nan)
    return {"start": np.asarray(starts, dtype=np.int64), "end": np.asarray(ends, dtype=np.int64), "o": nan.copy(), "h": nan.copy(), "l": nan.copy(),
            "c": np.asarray(c, dtype=np.float64), "v": nan.copy(), "vw": nan.copy(), "n": np.zeros(k)}


def candles(spec, size, t0=None, t1=None, eth="0"):
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(spec, size, t0, t1, parts), parts, t1)


def records(spec):
    """THE ENGINE'S RECORDS OF THE LINE: one per candle size the app has (candles.LineRecord, worked out for the trading days asked, from the
    universe's own matrix at that size), EACH EXACT TO ITS SIZE (candles.serves: the share at a size is not made of the share at a finer
    one) - the door reads the record of the size a rule names and no other; the files are the world's own."""
    split(spec)
    first = int(dq._load()["matrix"]["starts"][0])
    import world as _W
    return [record(spec, size, first) for size in reversed(_W.sizes_held()["name"])]   # a record for each size the world holds, each exact to its size, the largest first (the door reads the one a rule names)


def record(spec, size, first):
    """THE LINE AT ONE SIZE AS A RECORD (records), exact to it, its first candle at `first`: its candles the line's row (columns) - what a
    run read of it is what its two tables read (read_of: candles.LineRecord.reads)."""
    return _c.LineRecord(size, lambda t0, t1: columns(spec, size, t0, t1, _c.SESSION), XT.Calendar.xnys(), first, exact=True,
                         table_read=lambda at: read_of(spec, size, at))


def read_of(spec, size, at):
    """WHAT A RUN READ OF THE LINE THROUGH THE CANDLE HOLDING THE MOMENT `at`: what its two tables read there - each member's close and its
    SMA n over the set (facts.read_through: each line's code, the set's cells and membership; the share at a slot is made of that slot's
    values alone, share) - and the spec."""
    import facts as _f
    n, kind = split(spec)
    return "|".join([_f.read_through("close", kind, size, at, _c.SESSION, MATRIX), _f.read_through("sma:%d" % n, kind, size, at, _c.SESSION, MATRIX), spec])


def _selftest():
    """The share over hand tables of its own (each member's close and average at each slot, NaN where it has none) and the membership:
    a member is counted at a slot only where it is in the set with a close and its average (THE FULL COUNT: no value, not counted, in
    neither the count nor the total); fewer than two counted = none; columns() reads the close and the SMA n from facts.table (the one
    stepping owns the average and its own rig proves it); the spec grammar and its refusals."""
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
    nan = np.nan
    close = np.array([[10, 11, 12, 13, 14, 15],
                      [20, 19, 18, 17, 16, nan],
                      [30, nan, 31, 32, 33, nan],
                      [5, 6, 7, 8, 9, 10]], dtype=float)
    avg = np.array([[nan, 10, 11, 12, 13, 14],            # A: above from slot 1
                    [nan, 20, 19, nan, 17, nan],          # B: below; no value at slot 3
                    [nan, nan, 30, 31, 34, nan],          # C: no trade at slot 1; above at 2 and 3, below at 4
                    [nan, 5, 6, 7, 8, 9]], dtype=float)   # D: above; out of the set from slot 3
    member = np.ones((4, 6), dtype=bool)
    member[3, 3:] = False
    got = share(close, avg, member)
    # slot 0: none has a value -> none; 1: A, B, D (C no candle) -> 2 of 3; 2: all four -> 3 of 4; 3: A, C (B no value, D out) -> 2 of 2;
    # 4: A, B, C -> 1 of 3; 5: A alone -> fewer than two -> none
    want = [nan, 2 / 3, 3 / 4, 1.0, 1 / 3, nan]
    same = all((np.isnan(g) and np.isnan(w)) or (not np.isnan(g) and not np.isnan(w) and abs(g - w) < 1e-12) for g, w in zip(got, want))
    chk("THE SHARE BY HAND: a member counts at a slot only in the set with a close and its average there - no value, in neither the count nor the total (THE FULL COUNT); out of the set, not counted; fewer than two counted = none",
        same, got.tolist())
    import facts as _f
    S_ = 86_400 * 10 ** 9
    st_ = np.arange(6, dtype=np.int64) * S_
    asked = []
    hand = {"close": close, "sma:2": avg}

    def table(spec, kind, size, parts=_c.SESSION, matrix=None, upto=None, ids=None):
        asked.append((spec, kind, size))
        return {"ids": ["A", "B", "C", "D"], "row": {"A": 0, "B": 1, "C": 2, "D": 3}, "starts": st_, "ends": st_ + S_, "vals": hand[spec], "member": member, "key": ("rig", spec)}
    was = _f.table
    _f.table = table
    try:
        col = columns("breadth:2~usp500", "1D")
    finally:
        _f.table = was
    shown = [k for k in range(6) if not np.isnan(want[k])]
    chk("THE LINE READS THE ONE TABLE: columns() asks facts.table for the close and the SMA n of the universe at the size and draws their share, the candles with none left out",
        asked == [("close", "sp500", "1D"), ("sma:2", "sp500", "1D")] and col["start"].tolist() == st_[shown].tolist() and np.allclose(col["c"], [want[k] for k in shown]),
        (asked, col["start"].tolist(), col["c"].tolist()))
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
