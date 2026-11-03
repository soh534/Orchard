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
import copy
import functools
import sys

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
from memo import Memo
import world as W

MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix) - the same call: (the world, the set, the floor, the size, a, b, the parts)
_TABLES = Memo(16)                                # tables kept in memory per process (the newest) (memo.py: the request threads share it)
_FINAL = Memo(16)                                 # the candles the store can no longer write, stepped: (spec, set, size, parts, world, matrix, the first candle it can still write) -> their table and each member's machine after them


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
    return _stepped(M, spec)[0]


def _stepped(M, spec, start=None):
    """name x slot: each member's spec as of each slot - its machine stepped over the member's own candles in order, from `start` (a
    machine per member of M, in M's order, as it stood after the candles before M - stepped on as copies, never touched; None: a fresh
    one) or fresh. -> (the values, each member's machine after M's last slot). A cancelled ask stops at the next member."""
    import derivations as _dv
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
    after = []
    for i in range(M.n):
        _dv.check()
        m_ = copy.deepcopy(start[i]) if (start is not None and start[i] is not None) else I.machine(spec)[0]
        row = c_[i]
        for j in range(M.m):
            cj = row[j]
            if fed == "c":
                v = m_.step(float(cj) if cj == cj else None)
            else:
                v = m_.step(_bars(fields, i, j, starts, ends))
            if v is not None and v == v:
                out[i, j] = float(v)
        after.append(m_)
    return out, after


def _by_what_it_reads(fn):
    """KEPT BY WHAT IT READS (2026-11-04): a spec reaches `fn` as its expansion (indicators.resolve), so a key made from it can never serve what a
    changed saved line's old definition made."""
    @functools.wraps(fn)
    def read(spec, *a, **k):
        import indicators as I
        return fn(I.resolve(spec), *a, **k)
    return read


@_by_what_it_reads
def table(spec, kind, size, parts=_c.SESSION, matrix=None):
    """THE SPEC OVER THE SET AT THE SIZE, the whole history as far as the data reaches, in two pieces (2026-11-01, live tile numbers;
    the system's cost, piece C): the candles the store can no longer write, stepped once a final moment with each member's machine kept
    after them, and the candles after them, stepped on from copies of those machines for each reply of the market's data (world.matrix
    lays them as far as it reaches; the key names the reply, candles.known_by) - a reply's table costs its own candles, never the history
    again. Before it the whole table was keyed by the end of the slot under way, so the candle under way stood as first stepped until that
    slot ended. The names are the final piece's (a name the later candles lack reads NaN there - world.Joined's rule); the table's key
    rides it ("key") for the tables made from it (rank.table)."""
    ds = dq._load()
    cal = XT.Calendar.xnys()
    mk = matrix or MATRIX or W.matrix                                    # the world handed in (2026-10-26): the evaluator's tables are read in the world as it stands; the door says what each moment may see
    first = int(ds["matrix"]["starts"][0])
    end = XT.reach(cal, XT.now_ns(), size)                              # the end of the slot under way at the clock: the table reads to there, the world matrix as far as the data reaches
    final = _c.settled_through() * 1_000_000
    s_fin = XT.slot_at(cal, final, size, parts)
    cut = int(s_fin[0]) if s_fin is not None and s_fin[0] < final else final   # the first candle the store can still write (world.matrix's own split)
    cut = max(first, min(cut, end))
    fkey = (spec, kind, size, tuple(parts), ds["mtime"], id(mk), cut)
    F = _FINAL.get(fkey)
    if F is None:
        M = mk(ds, kind, dq.FLOOR, size, first, cut, parts)
        vals, after = _stepped(M, spec)
        F = _FINAL.put(fkey, {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64),
                              "ends": np.asarray(M.ends, dtype=np.int64), "vals": vals, "member": np.asarray(M.member, dtype=bool), "after": after, "key": fkey})
    if end <= cut:
        return F
    tkey = fkey + (end,) + tuple(_c.known_by(end))
    hit = _TABLES.get(tkey)
    if hit is not None:
        return hit
    R = mk(ds, kind, dq.FLOOR, size, cut, end, parts)                   # the candles the store can still write, as far as the data reaches
    vals_r, _after = _stepped(R, spec, [F["after"][F["row"][t]] if t in F["row"] else None for t in R.ids])
    rmap = np.array([R.row.get(t, -1) for t in F["ids"]], dtype=np.int64)
    has = rmap >= 0
    vals_t, mem_t = np.full((len(F["ids"]), R.m), np.nan), np.zeros((len(F["ids"]), R.m), dtype=bool)
    if R.m:
        vals_t[has] = vals_r[rmap[has]]
        mem_t[has] = np.asarray(R.member, dtype=bool)[rmap[has]]
    hit = {"ids": F["ids"], "row": F["row"], "starts": np.concatenate([F["starts"], np.asarray(R.starts, dtype=np.int64)]),
           "ends": np.concatenate([F["ends"], np.asarray(R.ends, dtype=np.int64)]), "vals": np.hstack([F["vals"], vals_t]),
           "member": np.hstack([F["member"], mem_t]), "key": tkey}
    return _TABLES.put(tkey, hit)


def slot_at(T, b):
    """The index of the candle holding the moment b (the last begun before it), or None before the first."""
    j = int(np.searchsorted(T["starts"], int(b) - 1, side="right")) - 1
    return None if j < 0 else j


def at(spec, kind, size, b, parts=_c.SESSION, matrix=None):
    """{id: the spec's value as of the candle holding b, or None} over the set's members on that candle's trading day. A rank in a
    universe (rank.py) is the ordering of its line's table - read here as a value too."""
    import indicators as I
    import rank as _rk
    spec = I.resolve(spec)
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

    mk = W.hand(["A", "B", "C"], st_, en_, F, member)                 # the world's own matrix over the hand candles (world.hand)
    M = mk(None, "sp500", None, "1D", 0, int(en_[-1]), None)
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
    load_was, settled_was, known_was = dq._load, _c.settled_through, _c.known_by

    laid = []
    MATRIX = lambda ds, kind, floor, size, a, b, parts: (laid.append((int(a), int(b))), mk(ds, kind, floor, size, a, b, parts))[1]   # the stretch asked, laid as world.matrix lays it
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64)}, "mtime": 0}
    ok1 = ok2 = False
    n1 = n1b = 0
    new = []
    try:
        _TABLES.clear()
        _FINAL.clear()
        col4 = at("sma:2", "sp500", "1D", int(en_[4]))                       # the candle holding the moment en_[4] - 1 ns = slot 4
        col0 = at("sma:2", "sp500", "1D", int(st_[0]) + 1)
        chk("AT THE CURSOR: the column at the candle holding the moment, members alone (B is out of the set on slot 4), None before a value",
            col4 == {"A": 17.0, "B": None, "C": 23.0} and col0 == {"A": None, "B": None, "C": None} and at("sma:2", "sp500", "1D", int(st_[0])) == {}, (col4, col0))
        # THE TABLE STEPPED ON FROM THE FINAL CANDLES (2026-11-01): from the fourth slot the store can still write
        reply = ["the first reply"]
        _c.settled_through = lambda: int(st_[3]) // 1_000_000
        _c.known_by = lambda t: (int(t), reply[0])
        _TABLES.clear()
        _FINAL.clear()
        laid.clear()
        whole = lambda spec: _values(mk(None, "sp500", None, "1D", 0, int(en_[-1]) + 1, None), spec)
        T1 = {s: table(s, "sp500", "1D")["vals"] for s in ("sma:2", "dollars", "sum:2(dollars)")}
        n1 = len(laid)
        table("sma:2", "sp500", "1D")
        n1b = len(laid)
        ok1 = all(np.array_equal(T1[s], whole(s), equal_nan=True) for s in T1)
        F["c"][:, 5] += 1.0
        mk = W.hand(["A", "B", "C"], st_, en_, F, member)                 # THE NEXT REPLY IS A NEW WORLD (world.hand copies its arrays: an edit in place never reached the matrix)
        reply[0] = "the next reply"
        T2 = table("sma:2", "sp500", "1D")["vals"]
        new = laid[n1b:]
        ok2 = np.array_equal(T2, whole("sma:2"), equal_nan=True) and not np.array_equal(T2, T1["sma:2"], equal_nan=True)
        F["c"][:, 5] -= 1.0
        mk = W.hand(["A", "B", "C"], st_, en_, F, member)
    finally:
        MATRIX = None
        dq._load, _c.settled_through, _c.known_by = load_was, settled_was, known_was
        _TABLES.clear()
        _FINAL.clear()
    chk("THE TABLE STEPPED ON FROM THE FINAL CANDLES (2026-11-01): the candles the store can no longer write stepped once, each member's machine kept after them, the rest "
        "stepped on from copies - the same values as one stepping over the whole history (SMA 2, the dollar volume, a sum of it); asked again with the same reply: nothing laid; "
        "with the next reply: only the candles after the final ones laid again, the values the whole stepping's of the new data",
        ok1 and n1 == 6 and n1b == n1 and ok2 and len(new) == 1 and new[0][0] == int(st_[3]), (ok1, ok2, n1, n1b, new))
    # KEPT BY WHAT IT READS (2026-11-04): a saved line's name is its expansion in the table's key, on a hand store
    import json
    import lines as _sl
    import tempfile
    from pathlib import Path
    hand = Path(tempfile.mkdtemp(prefix="orchard-facts-")) / "lines.json"
    rec = lambda spec: {"spec": spec, "words": "hand", "holes": [{"hole": "n", "words": "candles", "usual": 2}]}
    hand.write_text(json.dumps({"lines": {"hand": rec("sum:{n}(dollars)")}, "removed": []}), encoding="utf-8")
    path_was = _sl.PATH
    MATRIX = lambda ds, kind, floor, size, a, b, parts: mk(ds, kind, floor, size, a, b, parts)
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64)}, "mtime": 0}
    _sl.PATH = hand
    try:
        _c.settled_through = lambda: int(en_[-1]) // 1_000_000
        _c.known_by = lambda t: (int(t), "the reply")
        _TABLES.clear()
        _FINAL.clear()
        T_named, T_plain = table("$hand:2", "sp500", "1D"), table("sum:2(dollars)", "sp500", "1D")
        col = at("$hand:2", "sp500", "1D", int(en_[4]))
        hand.write_text(json.dumps({"lines": {"hand": rec("sum:{n}(volume)")}, "removed": []}), encoding="utf-8")
        T_changed = table("$hand:2", "sp500", "1D")
        chk("A SAVED LINE IN THE TABLE'S KEY: named or written it is one table, kept by its expansion; its definition changed, the key changes and the values are the new definition's - never the old table",
            T_named is T_plain and T_named["key"][0] == "sum:2(dollars)" and col == at("sum:2(dollars)", "sp500", "1D", int(en_[4]))
            and T_changed["key"][0] == "sum:2(volume)" and T_changed is not T_named and not np.array_equal(T_changed["vals"], T_named["vals"], equal_nan=True),
            (T_named["key"][0], T_changed["key"][0]))
    finally:
        _sl.PATH = path_was
        MATRIX = None
        dq._load, _c.settled_through, _c.known_by = load_was, settled_was, known_was
        _TABLES.clear()
        _FINAL.clear()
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
