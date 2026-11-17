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
  day or its line has none there. Each member's line is the one table's (facts.py: its machine stepped once per slot of the cut).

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
    cal = XT.Calendar.xnys()
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    make = lambda size: (lambda t0, t1: columns(spec, size, name, t0, t1, _c.SESSION, end=end))
    import world as _W
    return [_c.LineRecord(size, make(size), cal, first, exact=True) for size in reversed(_W.sizes_held()["name"])]


def _selftest():
    """The ranks by hand on a matrix built in memory: three members at 1-day candles over six slots, by SMA 2 of the close; a tie shares
    the better place; a member outside the set on a day is not ranked and not counted; a member without its average yet is not counted; a
    member's missed candle leaves its value standing (as of); the grammar and its refusals."""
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
    C = np.array([[10, 12, 14, 16, 18, 20],         # A: SMA 2 from slot 1: 11, 13, 15, 17, 19
                  [30, 28, np.nan, 26, 24, 22],     # B: 29 at slot 1, no trade at slot 2 (its average there: 28 alone), 26 alone at slot 3, then 25, 23
                  [11, 13, 16, 16, 30, 30]], dtype=float)   # C: 12, 14.5, 16, 23, 30 - ties A at slot 2? A 13 vs C 14.5 no; slot 3: A 15, C 16; slot 1: A 11 vs C 12
    member = np.array([[1, 1, 1, 1, 1, 1],
                       [1, 1, 1, 1, 0, 1],          # B out of the set on slot 4
                       [1, 1, 1, 1, 1, 1]], dtype=bool)
    S = 86_400 * 10 ** 9
    st_ = np.arange(6, dtype=np.int64) * S
    en_ = st_ + S

    import world as _W
    M_ = _W.hand(["A", "B", "C"], st_, en_, {"c": C}, member)(None, "sp500", None, "1D", 0, int(en_[-1]), None)   # the world's own matrix over the hand candles
    import facts as _f
    vals = _f._values(M_, "sma:2")                                     # the one table's values (facts.py owns the reading; its own rig proves it)
    got = _ranks(vals, member)
    # slot 0: no values; slot 1: B 29 > C 12 > A 11 -> B1 C2 A3; slot 2: B 28, C 14.5, A 13 -> B1 C2 A3; slot 3: B 26, C 16, A 15 -> B1 C2 A3
    # slot 4: B out of the set -> C 23 > A 17 -> C1 A2, B NaN; slot 5: C 30 > B 23 > A 19 -> C1 B2 A3
    want = [[np.nan, 3, 3, 3, 2, 3], [np.nan, 1, 1, 1, np.nan, 2], [np.nan, 2, 2, 2, 1, 1]]
    same = all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and a == b) for ra, rb in zip(got, want) for a, b in zip(ra, rb))
    chk("THE RANKS BY HAND: 1 = the largest; a member outside the set on a day is neither ranked nor counted; a member without its average yet is not counted", same, got.tolist())
    tie = _ranks(np.array([[5.0, 1.0], [5.0, 2.0], [3.0, 2.0], [np.nan, 4.0]]), np.ones((4, 2), dtype=bool))
    chk("A TIE SHARES THE BETTER PLACE: 5, 5, 3 -> 1, 1, 3; one without a value is not counted", tie[:, 0].tolist()[:3] == [1, 1, 3] and np.isnan(tie[3, 0]) and tie[:, 1].tolist() == [4, 2, 2, 1], tie.tolist())
    tb = _ranks(np.array([[5.0, 1.0], [5.0, 2.0], [3.0, 2.0], [np.nan, 4.0]]), np.ones((4, 2), dtype=bool), "bottom")
    chk("FROM THE BOTTOM, the same line: 5, 5, 3 -> 2, 2, 1; 1, 2, 2, 4 -> 1, 2, 2, 4; one without a value has no place", tb[:, 0].tolist()[:3] == [2, 2, 1] and np.isnan(tb[3, 0]) and tb[:, 1].tolist() == [1, 2, 2, 4], tb.tolist())
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
