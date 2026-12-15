"""RANK - WHERE A NAME STANDS AMONG A UNIVERSE'S MEMBERS, BY A LINE (2026-10-21: a strategy never names a ticker or a list; a
condition names a place in a measured ordering at that moment and the names are the output). At each candle of a size, the members of
the universe AS THEY STOOD on that candle's trading day are ordered by the latest value of a line computed on each member's own candles
of that size (the one builder, indicators.machine - SMA 50 of dollar volume, the return over 20 candles, anything with a candle-by-candle
machine), and a name's rank is its place: 1 = the largest. The one rule at every candle size.

  THE SPEC: 'rank~usp500(sma:50(dollars))' - the rank in the sp500 universe by SMA 50 of dollar volume; the security it is read FOR is
  the source tag every line carries ('~s/1D' this chart's security at 1-day candles, '~sNVDA@2018-01-02/1D' another's). The line inside
  reads the member's own candles and nothing else (no source tag of its own, no line that draws several).
  THE VALUE at a candle: 1 + the count of members whose value is larger (equals share the better place: 1, 2, 2, 4); counted over the
  members of the universe on the candle's trading day whose line has a value at that candle. NaN where the name is not a member that
  day or its line has none there. THE FULL COUNT: a slot where a member did not trade is not a candle - its line has no value there, so
  it has no place and is not counted in the others'; nothing is carried. Each member's line is the one table's (facts.table, the one
  stepping, owns and proves it).

  table(spec, size, parts) -> {ids, row, starts, ends, rank (name x slot)}, the whole history once per (spec, size, parts, world)
  columns(spec, size, name, t0, t1, parts) -> {start, end, c (the rank alone)}      records(spec, name) -> the engine's records
  split(spec) -> (kind, line) or None (not a rank spec)      is_spec(spec)

Run: python rank.py (rigs on a matrix built in memory)."""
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
_SPEC = re.compile(r"^rank~u([a-z0-9]+)\((.+)\)$")
_TABLES = Memo(8)                                 # (spec, size, parts, the world's mtime) -> the table: the whole history, once per process (memo.py: the request threads share it)


def split(spec):
    """'rank~usp500(sma:50(dollars))' -> ('sp500', 'sma:50(dollars)'); None when not a rank spec; a bad universe or line refused by name. A saved
    line's name in it is expanded first (indicators.resolve): what is memoized is the reading of the expanded string, which is pure."""
    import indicators as I
    return _split(I.resolve(spec))


@functools.lru_cache(maxsize=None)
def _split(spec):
    """A pure reading of the string, memoized (2026-10-24: the engine asked it at every candle fetch)."""
    import indicators as I
    m = _SPEC.match(spec) if isinstance(spec, str) else None
    if m is None or I._parse(spec).sep is not None:              # two ranks, a ratio of them: no rank
        return None
    kind, line = m.group(1), m.group(2)
    if kind not in KINDS:
        raise ValueError("a rank is within a universe the treemap has (%s): %r" % (", ".join(KINDS), kind))
    if I.split_source(line)[1:] != (None, None) or "~u" in line:   # a source TAG, read by the one parser - the distance's '~%~sma' is no source (2026-10-30)
        raise ValueError("the line a rank orders by reads each member's own candles: %r names a source" % line)
    kind_fed = I.line_machine(line)[1]                                  # one fact: a machine of several names the line a rank orders by
    import rules as _rl
    no = _rl.rank_refusal(line)
    if no:
        raise ValueError(no)
    return kind, line


def is_spec(spec):
    return split(spec) is not None


def _ranks(vals, member, end="top"):
    """name x slot -> each member's place among the members with a value at the slot, from `end` (group_facts.place_among, the one
    definition: from the top 1 = the largest, from the bottom 1 = the smallest; equals share the better place)."""
    import group_facts as _gf
    import world as _w
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        ok = _w.counted(member[:, j], vals[:, j])                    # in the set with a value at the slot (world.counted)
        if not ok.any():
            continue
        out[ok, j] = _gf.place_among(vals[ok, j], end=end)[0]
    return out


def table(spec, size, parts=_c.SESSION, matrix=None, upto=None):
    """`upto`: the moment read up to (facts.table: a past moment reads nothing live). THE RANK OF EVERY MEMBER AT EVERY CANDLE of `size` over the whole history: the ordering of the line's one table over the set
    (facts.table - every member's line as of each candle), once per (spec, size, parts) per world: {ids, row, starts, ends, rank}."""
    import facts as _f
    import indicators as I
    spec = I.resolve(spec)                                     # kept by what it reads: a changed saved line is another table
    kind, line = split(spec)
    T = _f.table(line, kind, size, parts, matrix or MATRIX, upto=upto)
    key = (spec, T["key"])                                     # the table it ranks, by that table's own key (the reply its later candles were read from)
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    hit = {"ids": T["ids"], "row": T["row"], "starts": T["starts"], "ends": T["ends"], "rank": _ranks(T["vals"], T["member"]), "bottom": _ranks(T["vals"], T["member"], "bottom")}   # one line of places, both ends
    return _TABLES.put(key, hit)


def columns(spec, size, name, t0=None, t1=None, parts=_c.SESSION, matrix=None, end="top"):
    """THE NAME'S RANK AT EACH CANDLE of `size` over [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the place alone, from
    the end named."""
    T = table(spec, size, parts, matrix, upto=t1)
    i = T["row"].get(name)
    starts, ends = T["starts"], T["ends"]
    if i is None:
        return _closes_only(starts[:0], ends[:0], starts[:0].astype(np.float64))
    r = T["rank" if end == "top" else "bottom"][i]
    show = ~np.isnan(r)
    if t0 is not None:
        show &= starts >= int(t0)
    if t1 is not None:
        show &= starts < int(t1)
    return _closes_only(starts[show], ends[show], r[show])


def _closes_only(starts, ends, c):
    k = len(starts)
    nan = np.full(k, np.nan)
    return {"start": np.asarray(starts, dtype=np.int64), "end": np.asarray(ends, dtype=np.int64), "o": nan.copy(), "h": nan.copy(), "l": nan.copy(),
            "c": np.asarray(c, dtype=np.float64), "v": nan.copy(), "vw": nan.copy(), "n": np.zeros(k)}


def candles(spec, size, name, t0=None, t1=None, eth="0"):
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(spec, size, name, t0, t1, parts), parts, t1)


def records(spec, name, end="top"):
    """THE ENGINE'S RECORDS OF THE NAME'S RANK (from the end named): one per candle size the app has (candles.LineRecord), each exact to its size (the rank at
    a size is not made of the rank at another) - the door reads the record of the size a rule names and no other."""
    split(spec)
    import rules as _rl
    import selection as _sel
    if isinstance(name, str) and name.startswith(_sel.GROUP_SIGN):
        raise ValueError(_rl.CIRCLE_NO_MEMBER)
    first = int(dq._load()["matrix"]["starts"][0])
    import world as _W
    return [record(spec, name, size, first, end) for size in reversed(_W.sizes_held()["name"])]


def record(spec, name, size, first, end="top"):
    """THE NAME'S RANK AT ONE SIZE AS A RECORD (records), exact to it, its first candle at `first`: its candles the table's row (columns) -
    what a run read of it is what its table read (read_of: candles.LineRecord.reads)."""
    return _c.LineRecord(size, lambda t0, t1: columns(spec, size, name, t0, t1, _c.SESSION, end=end), XT.Calendar.xnys(), first, exact=True,
                         table_read=lambda at: read_of(spec, name, size, at, end))


def read_of(spec, name, size, at, end="top"):
    """WHAT A RUN READ OF THE NAME'S RANK THROUGH THE CANDLE HOLDING THE MOMENT `at`: what the table of the line it orders by read there
    (facts.read_through: the line's code, the set's cells and membership - the places at a slot are made of that slot's values alone,
    _ranks) and which row of it, from which end. Every name's rank at one moment reads one table: read once per making."""
    import facts as _f
    import indicators as I
    spec = I.resolve(spec)
    kind, line = split(spec)
    return _f.read_through(line, kind, size, at, _c.SESSION, MATRIX) + "|" + repr((spec, name, end))


def _selftest():
    """The places by hand over a table of values of its own: three members over six slots; a tie shares
    the better place; a member outside the set on a day is not ranked and not counted; a member with no value at a slot (no average yet, or
    no trade there: THE FULL COUNT) has no place and is not counted; columns() reads the line from facts.table (the one stepping owns it
    and its own rig proves it); the grammar and its refusals."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    chk("the grammar: rank~usp500(sma:50(dollars)) -> (sp500, sma:50(dollars)); an average alone; not a rank spec -> None",
        split("rank~usp500(sma:50(dollars))") == ("sp500", "sma:50(dollars)") and split("rank~uworld(ret:2)") == ("world", "ret:2") and split("sma:50") is None and split("breadth:50~usp500") is None)
    refused = {}
    for bad in ("rank~uabc(sma:2)", "rank~usp500(sma:2~sQQQ@2018-01-02/1D)", "rank~usp500(macd:12,26,9)"):
        try:
            split(bad)
            refused[bad] = None
        except ValueError as ex:
            refused[bad] = str(ex)
    chk("refused by name: a universe the treemap does not have; a line with a source of its own; a line that draws several",
        all(refused[b] for b in refused) and "universe" in refused["rank~uabc(sma:2)"] and "source" in refused["rank~usp500(sma:2~sQQQ@2018-01-02/1D)"] and "several" in refused["rank~usp500(macd:12,26,9)"], refused)
    nan = np.nan
    vals = np.array([[nan, 11, 13, 15, 17, 19],          # A
                     [nan, 29, nan, 27, 25, 23],         # B: no value at slot 2 (it did not trade); out of the set at slot 4
                     [nan, 12, 14.5, 16, 23, 30]])       # C
    member = np.array([[1, 1, 1, 1, 1, 1],
                       [1, 1, 1, 1, 0, 1],
                       [1, 1, 1, 1, 1, 1]], dtype=bool)
    got, low = _ranks(vals, member), _ranks(vals, member, "bottom")
    # slot 0: no values; 1: B C A; 2: B has no value -> C 1, A 2 (from the bottom A 1, C 2); 3: B C A; 4: B out -> C A; 5: C B A
    want = [[nan, 3, 2, 3, 2, 3], [nan, 1, nan, 1, nan, 2], [nan, 2, 1, 2, 1, 1]]
    want_low = [[nan, 1, 1, 1, 1, 1], [nan, 3, nan, 3, nan, 2], [nan, 2, 2, 2, 2, 3]]
    eq = lambda g, w: all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and a == b) for ra, rb in zip(g, w) for a, b in zip(ra, rb))
    chk("THE PLACES BY HAND, FROM BOTH ENDS: 1 = the largest; a member with no value at a slot has no place and is not counted in the others' (THE FULL COUNT: never last); a member outside the set on a day is neither placed nor counted",
        eq(got, want) and eq(low, want_low), (got.tolist(), low.tolist()))
    import facts as _f
    S = 86_400 * 10 ** 9
    st_ = np.arange(6, dtype=np.int64) * S
    asked = []

    def table(spec, kind, size, parts=_c.SESSION, matrix=None, upto=None, ids=None):
        asked.append((spec, kind, size))
        return {"ids": ["A", "B", "C"], "row": {"A": 0, "B": 1, "C": 2}, "starts": st_, "ends": st_ + S, "vals": vals, "member": member, "key": ("rank's rig", spec)}
    was = _f.table
    _f.table = table
    try:
        col = columns("rank~usp500(sma:2(dollars))", "1D", "B")
    finally:
        _f.table = was
    chk("THE PLACE READS THE ONE TABLE: columns() asks facts.table for the line inside, of the universe at the size, and draws the name's place, the candles where it has none left out",
        asked == [("sma:2(dollars)", "sp500", "1D")] and col["start"].tolist() == st_[[1, 3, 5]].tolist() and col["c"].tolist() == [1, 1, 2], (asked, col["start"].tolist(), col["c"].tolist()))
    tie = _ranks(np.array([[5.0, 1.0], [5.0, 2.0], [3.0, 2.0], [np.nan, 4.0]]), np.ones((4, 2), dtype=bool))
    chk("A TIE SHARES THE BETTER PLACE: 5, 5, 3 -> 1, 1, 3; one without a value is not counted", tie[:, 0].tolist()[:3] == [1, 1, 3] and np.isnan(tie[3, 0]) and tie[:, 1].tolist() == [4, 2, 2, 1], tie.tolist())
    tb = _ranks(np.array([[5.0, 1.0], [5.0, 2.0], [3.0, 2.0], [np.nan, 4.0]]), np.ones((4, 2), dtype=bool), "bottom")
    chk("FROM THE BOTTOM, the same line: 5, 5, 3 -> 2, 2, 1; 1, 2, 2, 4 -> 1, 2, 2, 4; one without a value has no place", tb[:, 0].tolist()[:3] == [2, 2, 1] and np.isnan(tb[3, 0]) and tb[:, 1].tolist() == [1, 2, 2, 4], tb.tolist())
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
