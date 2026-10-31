"""FACTS - ONE SPEC OF THE LANGUAGE, FOR EVERY MEMBER OF A SET, AT EVERY CANDLE (2026-10-21: one fact, one definition, one
place; the chart's indicators, the treemap's measures and the rules' sources are the same specs). The table of a spec over a set at a
size: name x slot, each cell the spec's value for that member at that candle - its machine (indicators.machine, the one builder) stepped
once per SLOT OF THE CUT in time order over the member's cells of the set's matrix (world.matrix), so no cell can see past its own
candle; a slot the member did not trade is fed as a candle with no trades (None; a bar with no numbers), so 'the last n candles' are the
cut's last n moments for every member alike (SATS, trading 1 slot in 21, sums the dollars of that one, not of its last 21 trades months
back) - the treemap's law of the window; NaN where the machine has no value.
Beside it the membership (name x slot: in the set on the slot's trading day). The treemap reads a column at its cursor (at); a rank is
the ordering of a column (rank.py); breadth the share of members where a condition on two columns holds (breadth.py); the engine reads
a member's row through the door as records exact to their size (the door's clock decides what has ended - nothing here bypasses it).

  table(spec, kind, size, parts) -> {ids, row, starts, ends, vals, member}   the whole history, once per (spec, set, size, world) in memory
  at(spec, kind, size, b, parts) -> {id: value or None}                      the column at the candle holding the moment b, members alone
  THE UNITS at the seam: the matrix carries volume in shares; the candle service's one unit is millions (candles.dicts), so a bar fed to a
  machine carries v in millions - one conversion, here.

Run: python facts.py (rigs on a matrix built in memory)."""
import sys

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
from memo import Memo
import world as W

MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix) - the same call: (the world, the set, the floor, the size, a, b, the parts)
_TABLES = Memo(16)                                # tables kept in memory per process (the newest) (memo.py: the request threads share it)


def value_spec(spec):
    """IS THIS A VALUE LINE OF THE LANGUAGE - one number per name per candle, fit for a treemap's colour or tiling and for a rule's row:
    a machine of the registry drawing one line (sma:50, ret:21, sum:21(dollars), rsi:2 ...), a ratio or a distance of two, a rank in a
    universe; its source tag split off. Not a universe's own line (breadth: the same number for every name), not a line that draws
    several, not a reader (swings, a strategy)."""
    import indicators as I
    import rank as _rk
    if not isinstance(spec, str) or not spec:
        return False
    base = I.split_source(spec)[0]
    if _rk.is_spec(base):
        return True
    if I.ratio_sep(base):
        return True
    try:
        _m, _k, fan = I.machine(base)
    except ValueError:
        return False
    return fan is None


def signed(spec):
    """Does the value sit on both sides of zero (a return, a distance, a change) - the treemap centres its colour on 0 for it."""
    import indicators as I
    import rules as RL
    base = I.split_source(spec)[0]
    if I.spec_name(base) == "ret" or I.ratio_sep(base) == I.DIST_SEP or I.split_deriv(base)[1]:
        return True
    m = RL.measures(base, None)
    return bool(m and (m[0] in ("return", "distance") or str(m[0]).startswith("change of")))


def _bars(fields, i, j, starts, ends):
    bar = {k: (None if np.isnan(a[i, j]) else float(a[i, j])) for k, a in fields.items()}   # a slot not traded: every number None (a candle with no trades)
    if bar.get("v") is not None:
        bar["v"] = bar["v"] / 1e6                                         # shares -> millions, the candle service's unit
    bar["start"], bar["end"] = int(starts[j]), int(ends[j])
    return bar


def _values(M, spec):
    """name x slot: each member's spec as of each slot - its machine stepped over the member's own candles in order."""
    import indicators as I
    _m0, fed, fan = I.machine(spec)
    if fan:
        raise ValueError("%s draws several lines: a fact over a set is one number per member" % spec)
    name = I.spec_name(spec)
    if name in I.BENCH_NEEDS or name in I.NEEDS_FLOW or name in I.WINDOWED:
        raise ValueError("%s reads more than the candles (a benchmark, the money flow or the window): not a fact over a set yet" % spec)
    fields = {f: np.asarray(M.vals(f, 0, M.m, masked=False), dtype=np.float64) for f in ("o", "h", "l", "c", "v", "vw", "n") if f in M.fields}
    c_ = fields["c"]
    starts, ends = np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64)
    out = np.full((M.n, M.m), np.nan)
    for i in range(M.n):
        m_ = I.machine(spec)[0]
        row = c_[i]
        for j in range(M.m):
            cj = row[j]
            if fed == "c":
                v = m_.step(float(cj) if cj == cj else None)
            else:
                v = m_.step(_bars(fields, i, j, starts, ends))
            if v is not None and v == v:
                out[i, j] = float(v)
    return out


def table(spec, kind, size, parts=_c.SESSION, matrix=None):
    """THE SPEC OVER THE SET AT THE SIZE, the whole history, once per (spec, set, size, parts) per world."""
    ds = dq._load()
    reach = XT.reach(XT.Calendar.xnys(), XT.now_ns(), size)   # the moment the data reaches (exchange_time.reach) - A TABLE IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): read before the key
    key = (spec, kind, size, parts, ds["mtime"], id(matrix or MATRIX), reach)
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    mx = ds["matrix"]
    first = int(mx["starts"][0])
    M = (matrix or MATRIX or W.matrix)(ds, kind, dq.FLOOR, size, first, reach, parts)   # the world handed in (2026-10-26): the evaluator's tables are read in the world as it stands; the door says what each moment may see
    hit = {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64),
           "ends": np.asarray(M.ends, dtype=np.int64), "vals": _values(M, spec), "member": np.asarray(M.member, dtype=bool)}
    return _TABLES.put(key, hit)


def slot_at(T, b):
    """The index of the candle holding the moment b (the last begun before it), or None before the first."""
    j = int(np.searchsorted(T["starts"], int(b) - 1, side="right")) - 1
    return None if j < 0 else j


def at(spec, kind, size, b, parts=_c.SESSION, matrix=None):
    """{id: the spec's value as of the candle holding b, or None} over the set's members on that candle's trading day. A rank in a
    universe (rank.py) is the ordering of its line's table - read here as a value too."""
    import rank as _rk
    if _rk.is_spec(spec):
        R = _rk.table(spec, size, parts, matrix)
        T = table(_rk.split(spec)[1], _rk.split(spec)[0], size, parts, matrix)
        vals = R["rank"]
    else:
        T = table(spec, kind, size, parts, matrix)
        vals = T["vals"]
    j = slot_at(T, b)
    if j is None:
        return {}
    v, m = vals[:, j], T["member"][:, j]
    return {t: (None if (not m[i] or np.isnan(v[i])) else float(v[i])) for i, t in enumerate(T["ids"])}


def _selftest():
    """Facts by hand on a matrix built in memory: three members, six candles; SMA 2 of the close ('c' fed) and the dollar volume ('bar'
    fed, volume in shares converted to millions); a missed candle leaves the value standing; a non-member slot is outside at(); the
    refusals (several lines, a benchmark)."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    C = np.array([[10, 12, 14, 16, 18, 20], [30, 28, np.nan, 26, 24, 22], [11, 13, 16, 16, 30, 30]], dtype=float)
    V = np.full((3, 6), 2e6); V[1, 2] = np.nan
    VW = C.copy()
    member = np.ones((3, 6), dtype=bool); member[1, 4] = False
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(6, dtype=np.int64) * S, np.arange(6, dtype=np.int64) * S + S
    F = {"c": C, "v": V, "vw": VW}

    class _M:
        n, m, ids, fields = 3, 6, ["A", "B", "C"], ["c", "v", "vw"]
        starts, ends = st_, en_

        def __init__(self):
            self.member = member

        def vals(self, field, j0, j1, masked=True):
            return F[field][:, j0:j1]
    M = _M()
    sma = _values(M, "sma:2")
    want = [[np.nan, 11, 13, 15, 17, 19], [np.nan, 29, 28, 26, 25, 23], [np.nan, 12, 14.5, 16, 23, 30]]
    same = all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and abs(a - b) < 1e-12) for ra, rb in zip(sma, want) for a, b in zip(ra, rb))
    chk("A 'c' MACHINE OVER THE SET, ONCE PER SLOT OF THE CUT: SMA 2 of the closes among the last two slots - B's untraded slot 2 is a candle with no close, so its average there is 28 alone and 26 alone at slot 3; none before two slots",
        same, sma.tolist())
    dl = _values(M, "dollars")
    chk("A 'bar' MACHINE OVER THE SET: dollar volume = volume (shares -> millions) x VWAP, in $ millions: A's first candle 2 M shares x 10 = 20; B's untraded slot has none",
        abs(dl[0, 0] - 20.0) < 1e-9 and abs(dl[1, 1] - 56.0) < 1e-9 and np.isnan(dl[1, 2]) and abs(dl[1, 3] - 52.0) < 1e-9 and abs(dl[2, 5] - 60.0) < 1e-9, dl.tolist())
    sm = _values(M, "sum:2(dollars)")
    chk("A SUM OVER THE CUT'S LAST TWO SLOTS: B at slot 2 = its slot 1 alone (56), at slot 3 = 52 alone - the untraded slot adds nothing and counts as one of the two",
        abs(sm[1, 2] - 56.0) < 1e-9 and abs(sm[1, 3] - 52.0) < 1e-9 and abs(sm[0, 1] - 44.0) < 1e-9, sm.tolist())
    global MATRIX
    load_was = dq._load
    MATRIX = lambda ds, kind, floor, size, a, b, parts: M
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64)}, "mtime": 0}
    try:
        _TABLES.clear()
        col4 = at("sma:2", "sp500", "1D", int(en_[4]))                       # the candle holding the moment en_[4] - 1 ns = slot 4
        col0 = at("sma:2", "sp500", "1D", int(st_[0]) + 1)
        chk("AT THE CURSOR: the column at the candle holding the moment, members alone (B is out of the set on slot 4), None before a value",
            col4 == {"A": 17.0, "B": None, "C": 23.0} and col0 == {"A": None, "B": None, "C": None} and at("sma:2", "sp500", "1D", int(st_[0])) == {}, (col4, col0))
        asked_b, pin_was = [], XT._PINNED
        MATRIX = lambda ds, kind, floor, size, a, b, parts: (asked_b.append(b), M)[1]
        _TABLES.clear()
        try:
            XT._PINNED = str(XT.et("2025-03-04", "11:10") // 1_000_000)
            table("sma:2", "sp500", "1h")
            table("sma:2", "sp500", "1h")
            XT._PINNED = str(XT.et("2025-03-04", "12:40") // 1_000_000)
            table("sma:2", "sp500", "1h")
        finally:
            XT._PINNED = pin_was
        chk("A TABLE IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): asked twice at one moment it is laid once; an hour later the data reaches further and it is laid again, through the new reach",
            len(asked_b) == 2 and asked_b[1] > asked_b[0], [XT.wall(int(b)) for b in asked_b])
    finally:
        MATRIX = None
        dq._load = load_was
        _TABLES.clear()
    refused = {}
    for bad in ("macd:12,26,9", "beta:63"):
        try:
            _values(M, bad)
            refused[bad] = None
        except ValueError as ex:
            refused[bad] = str(ex)
    chk("refused by name: a line that draws several; one that reads a benchmark", all(refused.values()) and "several" in refused["macd:12,26,9"] and "benchmark" in refused["beta:63"], refused)
    chk("WHAT IS A VALUE LINE: a one-line machine, a ratio, a distance, a rank - yes; breadth (one number for the whole set), MACD (several lines), a reader - no; a distance and a return are signed, an average is not",
        value_spec("sma:50(dollars)") and value_spec("close~/~sma:50") and value_spec("close~%~sma:50") and value_spec("rank~usp500(sma:50(dollars))") and value_spec("ret:21")
        and not value_spec("breadth:50~usp500") and not value_spec("macd:12,26,9") and not value_spec("swingsatr:2") and not value_spec("")
        and signed("close~%~sma:50") and signed("ret:21") and signed("sma:50~d") and not signed("sma:50(dollars)") and not signed("close~/~sma:50"))
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
