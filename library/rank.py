"""RANK - WHERE A NAME STANDS AMONG A UNIVERSE'S MEMBERS, BY A LINE (2026-10-21: a strategy never names a ticker or a list; a
condition names a place in a measured ordering at that moment and the names are the output). At each candle of a size, the members of
the universe AS THEY STOOD on that candle's trading day are ordered by the latest value of a line computed on each member's own candles
of that size (the one builder, indicators.machine - SMA 50 of dollar volume, the return over 20 candles, anything with a candle-by-candle
machine), and a name's rank is its place: 1 = the largest. The one rule at every candle size.

  THE SPEC: 'rank~usp500(sma:50(dollars))' - the rank in the sp500 universe by SMA 50 of dollar volume; the security it is read FOR is
  the source tag every line carries ('~s/1D' this chart's security at 1-day candles, '~sNVDA@2018-01-02/1D' another's). The line inside
  reads the member's own candles and nothing else (no source tag of its own, no line that draws several).
  THE VALUE at a candle: 1 + the count of members whose value is larger (equals share the better place: 1, 2, 2, 4); counted over the
  members of the universe on the candle's trading day whose line has a value as of that candle. NaN where the name is not a member that
  day or its line has none yet. A member's value AS OF a candle is its line's latest output (a candle it did not trade feeds nothing;
  the value stands) - the same reading the member's own chart gives.

  table(spec, size, parts) -> {ids, row, starts, ends, rank (name x slot)}, the whole history once per (spec, size, parts, world)
  columns(spec, size, name, t0, t1, parts) -> {start, end, c (the rank alone)}      records(spec, name) -> the engine's records
  split(spec) -> (kind, line) or None (not a rank spec)      is_spec(spec)

Run: python rank.py (rigs on a matrix built in memory)."""
import re
import sys

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import world as W

KINDS = ("sp500", "sp500macro", "expanded", "world")
SIZES = ("1m", "5m", "15m", "1h", "2h", "4h", "1D", "1W", "1M")   # the candle sizes the chart offers (breadth.SIZES: one list owed)
MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix)
_SPEC = re.compile(r"^rank~u([a-z0-9]+)\((.+)\)$")
_TABLES = {}                                      # (spec, size, parts, the world's mtime) -> the table: the whole history, once per process


def split(spec):
    """'rank~usp500(sma:50(dollars))' -> ('sp500', 'sma:50(dollars)'); None when not a rank spec; a bad universe or line refused by name."""
    m = _SPEC.match(spec) if isinstance(spec, str) else None
    if m is None:
        return None
    kind, line = m.group(1), m.group(2)
    if kind not in KINDS:
        raise ValueError("a rank is within a universe the treemap has (%s): %r" % (", ".join(KINDS), kind))
    if "~s" in line or "~u" in line:
        raise ValueError("the line a rank orders by reads each member's own candles: %r names a source" % line)
    import indicators as I
    _m, kind_fed, fan = I.machine(line)
    if fan:
        raise ValueError("%s draws several lines: a rank orders by one" % line)
    return kind, line


def is_spec(spec):
    return split(spec) is not None


def _ranks(vals, member):
    """name x slot -> each member's place among the members with a value at the slot (1 = the largest; equals share the better place)."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        ok = member[:, j] & ~np.isnan(vals[:, j])
        if not ok.any():
            continue
        v = vals[ok, j]
        neg_sorted = np.sort(-v)                                        # ascending in -v: the count of values larger than x = the count of -values below -x
        out[ok, j] = np.searchsorted(neg_sorted, -v, side="left") + 1
    return out


def _as_of(M, line):
    """name x slot: each member's line, its latest output as of each slot (the machine fed the member's candles where it has one)."""
    import indicators as I
    fields = {f: np.asarray(M.vals(f, 0, M.m, masked=False), dtype=np.float64) for f in ("o", "h", "l", "c", "v", "vw", "n") if f in M.fields}
    c_ = fields["c"]
    out = np.full((M.n, M.m), np.nan)
    _m0, fed, _fan = I.machine(line)
    for i in range(M.n):
        m_ = I.machine(line)[0]
        last = None
        for j in range(M.m):
            cj = c_[i, j]
            if not np.isnan(cj):
                if fed == "c":
                    v = m_.step(float(cj))
                else:
                    bar = {k: (None if np.isnan(a[i, j]) else float(a[i, j])) for k, a in fields.items()}
                    bar["start"], bar["end"] = int(M.starts[j]), int(M.ends[j])
                    v = m_.step(bar)
                if v is not None and not (isinstance(v, float) and np.isnan(v)):
                    last = float(v)
            if last is not None:
                out[i, j] = last
    return out


def table(spec, size, parts=_c.SESSION, matrix=None):
    """THE RANK OF EVERY MEMBER AT EVERY CANDLE of `size` over the whole history, once per (spec, size, parts) per world: {ids, row,
    starts, ends, rank}. The members' candles come from the world's matrix of the universe at `size`."""
    kind, line = split(spec)
    ds = dq._load()
    key = (spec, size, parts, ds["mtime"], id(matrix or MATRIX))
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    mx = ds["matrix"]
    first = int(mx["starts"][0])
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = (lambda s: now if s is None else max(now, int(s[1])))(XT.span(cal, now, size))
    M = (matrix or MATRIX or W.matrix)(kind, dq.FLOOR, size, first, reach, parts)
    vals = _as_of(M, line)
    member = np.asarray(M.member, dtype=bool)
    hit = {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64),
           "ends": np.asarray(M.ends, dtype=np.int64), "rank": _ranks(vals, member)}
    if len(_TABLES) >= 8:
        _TABLES.pop(next(iter(_TABLES)))
    _TABLES[key] = hit
    return hit


def columns(spec, size, name, t0=None, t1=None, parts=_c.SESSION, matrix=None):
    """THE NAME'S RANK AT EACH CANDLE of `size` over [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the rank alone."""
    T = table(spec, size, parts, matrix)
    i = T["row"].get(name)
    starts, ends = T["starts"], T["ends"]
    if i is None:
        return _closes_only(starts[:0], ends[:0], starts[:0].astype(np.float64))
    r = T["rank"][i]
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
    return _c.dicts(columns(spec, size, name, t0, t1, parts))


def records(spec, name):
    """THE ENGINE'S RECORDS OF THE NAME'S RANK: one per candle size the app has (candles.LineRecord), each exact to its size (the rank at
    a size is not made of the rank at another) - the door reads the record of the size a rule names and no other."""
    split(spec)
    cal = XT.Calendar.xnys()
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    make = lambda size: (lambda t0, t1: columns(spec, size, name, t0, t1, _c.SESSION))
    return [_c.LineRecord(size, make(size), cal, first, lambda: set(), exact=True) for size in reversed(SIZES)]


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
        split("rank~usp500(sma:50(dollars))") == ("sp500", "sma:50(dollars)") and split("rank~uworld(sma:2)") == ("world", "sma:2") and split("sma:50") is None and split("breadth:50~usp500") is None)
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
                  [30, 28, np.nan, 26, 24, 22],     # B: 29 at slot 1, misses slot 2 (29 stands), 27 at slot 3 (28, 26), 25, 23
                  [11, 13, 16, 16, 30, 30]], dtype=float)   # C: 12, 14.5, 16, 23, 30 - ties A at slot 2? A 13 vs C 14.5 no; slot 3: A 15, C 16; slot 1: A 11 vs C 12
    member = np.array([[1, 1, 1, 1, 1, 1],
                       [1, 1, 1, 1, 0, 1],          # B out of the set on slot 4
                       [1, 1, 1, 1, 1, 1]], dtype=bool)
    S = 86_400 * 10 ** 9
    st_ = np.arange(6, dtype=np.int64) * S
    en_ = st_ + S

    mem_ = member

    class _M:
        n, m, ids, fields = 3, 6, ["A", "B", "C"], ["c"]
        starts, ends, member = st_, en_, mem_

        def vals(self, field, j0, j1, masked=True):
            return C[:, j0:j1]
    vals = _as_of(_M(), "sma:2")
    want_v = [[np.nan, 11, 13, 15, 17, 19], [np.nan, 29, 29, 27, 25, 23], [np.nan, 12, 14.5, 16, 23, 30]]
    same_v = all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and abs(a - b) < 1e-12) for ra, rb in zip(vals, want_v) for a, b in zip(ra, rb))
    chk("EACH MEMBER'S LINE AS OF EACH CANDLE: SMA 2 stepped on the member's own candles; a missed candle leaves the value standing", same_v, vals.tolist())
    got = _ranks(vals, member)
    # slot 0: no values; slot 1: B 29 > C 12 > A 11 -> B1 C2 A3; slot 2: B 29, C 14.5, A 13 -> B1 C2 A3; slot 3: B 27, C 16, A 15 -> B1 C2 A3
    # slot 4: B out of the set -> C 23 > A 17 -> C1 A2, B NaN; slot 5: C 30 > B 23 > A 19 -> C1 B2 A3
    want = [[np.nan, 3, 3, 3, 2, 3], [np.nan, 1, 1, 1, np.nan, 2], [np.nan, 2, 2, 2, 1, 1]]
    same = all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and a == b) for ra, rb in zip(got, want) for a, b in zip(ra, rb))
    chk("THE RANKS BY HAND: 1 = the largest; a member outside the set on a day is neither ranked nor counted; a member without its average yet is not counted", same, got.tolist())
    tie = _ranks(np.array([[5.0, 1.0], [5.0, 2.0], [3.0, 2.0], [np.nan, 4.0]]), np.ones((4, 2), dtype=bool))
    chk("A TIE SHARES THE BETTER PLACE: 5, 5, 3 -> 1, 1, 3; one without a value is not counted", tie[:, 0].tolist()[:3] == [1, 1, 3] and np.isnan(tie[3, 0]) and tie[:, 1].tolist() == [4, 2, 2, 1], tie.tolist())
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
