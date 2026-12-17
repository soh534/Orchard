"""FACTS - ONE SPEC OF THE LANGUAGE, FOR EVERY MEMBER OF A SET, AT EVERY CANDLE (one fact, one definition, one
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
  at(spec, kind, size, b, parts) -> a reading (reading())                    the column at the candle holding the moment b: each name's value, or the reason it has none
  reading(values, why) -> {"values", "why"}                                   ONE SHAPE FOR EVERY READING: every name without a value carries its reason
  THE UNITS at the seam: the matrix carries volume in shares; the candle service's one unit is millions (candles.dicts), so a bar fed to a
  machine carries v in millions - one conversion, here.

Run: python facts.py (rigs on a matrix built in memory)."""
import copy
import functools
import hashlib
import math
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import kept as KP
from memo import Memo
import tables as TB
import world as W

MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix) - the same call: (the world, the set, the floor, the size, a, b, the parts)
KEEP = None                                       # rigs only: the folder a table over hand candles is kept in (the world's are in tables.ROOT)
_FED = ("o", "h", "l", "c", "v", "vw", "n")       # the numbers of a candle a machine may read
_CODE = {}                                        # the code a line's table is made by: this process works it out once
_TABLES = Memo(16)                                # tables kept in memory per process (the newest) (memo.py: the request threads share it)
_FINAL = Memo(16)                                 # the candles the store can no longer write, stepped: (spec, set, size, parts, world, matrix, the first candle it can still write) -> their table and each member's machine after them


NOT_IN_SET = "not in the set at this candle"
NO_CANDLE = "no candle at the moment"                                 # the name did not trade on the candle the reading is read at


def reading(values, why):
    """ONE SHAPE FOR EVERY READING (a measure or a line over a set's names at a moment): {"values": {id: its value or None}, "why": {id: the
    reason it has none}}. A reading with no value for a name says why in its own words, made where the value is made (no crowd: fewer than n
    names moved its way over the crowd window; no candle at the moment; too few candles for its window); the reply carries the reasons beside
    the values and the page says them. A name without a value and without a reason, or a reason beside a value, is a defect: refused here,
    where every reading is made."""
    bare = sorted(str(t) for t, v in values.items() if v is None and not why.get(t))
    stray = sorted(str(t) for t in why if values.get(t) is not None)
    if bare or stray:
        raise RuntimeError("a reading must give the reason for every name it has no value for, and none for a value: %s" % "; ".join(
            x for x in (("no reason for " + ", ".join(bare[:8])) if bare else "", ("a reason beside a value for " + ", ".join(stray[:8])) if stray else "") if x))
    return {"values": values, "why": {t: why[t] for t in why}}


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
        I.fact(base)
    except ValueError:
        return False
    return True


def signed(spec):
    """Does the value sit on both sides of zero (a return, a distance, a change) - the treemap centres its colour on 0 for it."""
    import indicators as I
    import rules as RL
    base = I.split_source(spec)[0]
    if I.spec_name(base) == "ret" or I.ratio_sep(base) == I.DIST_SEP or I.split_deriv(base)[1]:
        return True
    leaf, inner = base, I.split_of(base)[1]
    while inner is not None:                                          # money coming in or going out sits on both sides of zero, under any machine over it
        leaf, inner = inner, I.split_of(inner)[1]
    if I.spec_name(leaf) == "flow":
        return True
    m = RL.measures(base, None)
    return bool(m and (m[0] in ("return", "distance", "cmf") or str(m[0]).startswith("change of")))


def _values(M, spec):
    """name x slot: each member's spec as of each slot - its machine stepped over the member's own candles in order."""
    return _stepped(M, spec)[0]


def _stepped(M, spec, start=None, begin=None, stop=None):
    """name x slot: each member's spec as of each slot - its machine stepped over the member's own candles in order, from `start` (a
    machine per member of M, in M's order, as it stood after the candles before M - stepped on as copies, never touched; None: a fresh
    one) or fresh, from the slot `begin` says for each member (None: the first) up to the slot `stop` (None: the last); NaN outside.
    -> (the values, each member's machine after the last slot stepped). The asking job is checked at each member."""
    import derivations as _dv
    import indicators as I
    line, read = I.fact(spec)                                           # the fact's machine and the output it reads (a machine of several: the one its text names)
    _m0, fed, _outs, _bare = I.machine(line)
    name = I.spec_name(line)
    if name in I.BENCH_NEEDS or name in I.NEEDS_FLOW or name in I.WINDOWED:
        raise ValueError("%s reads more than the candles (a benchmark, the money flow or the window): not a fact over a set yet" % spec)
    stop = M.m if stop is None else int(stop)
    lo = min(stop, min(begin)) if (begin is not None and len(begin)) else 0
    names = ["c"] if fed == "c" else [f for f in _FED if f in M.fields]
    fields = {f: np.asarray(M.vals(f, lo, stop, masked=False), dtype=np.float64) for f in names}
    starts = np.asarray(M.starts, dtype=np.int64)[lo:stop].tolist()
    ends = np.asarray(M.ends, dtype=np.int64)[lo:stop].tolist()
    width = stop - lo
    out = np.full((M.n, M.m), np.nan)
    after = []
    for i in range(M.n):
        _dv.check()
        m_ = copy.deepcopy(start[i]) if (start is not None and start[i] is not None) else I.machine(line)[0]
        first = 0 if begin is None else max(0, int(begin[i]) - lo)
        got = [math.nan] * width
        if fed == "c":
            fed_i = fields["c"][i, first:width].tolist()                     # the member's closes: a slot it did not trade has none, and is no step (indicators.Over)
        else:
            rows = [(f, fields[f][i].tolist()) for f in names]
            fed_i = []
            for j in range(first, width):
                bar = {f: (r[j] if r[j] == r[j] else None) for f, r in rows}    # a slot not traded: every number None (a candle with no trades)
                if bar.get("v") is not None:
                    bar["v"] = bar["v"] / 1e6                                  # shares -> millions, the candle service's unit
                bar["start"], bar["end"] = starts[j], ends[j]
                fed_i.append(bar)
        got[first:width] = [math.nan if (v is None or v != v) else float(v) for v in I.over([(m_, read)], fed_i)]   # the one stepping (indicators.over)
        out[i, lo:stop] = got
        after.append(m_)
    return out, after


def _line_code(spec):
    """The code a line's table is made by: its machine as built and the stepping (kept.built_id), never the rest of the machines' module."""
    if spec not in _CODE:
        import indicators as I
        line, out = I.fact(spec)
        _CODE[spec] = KP.built_id((I.machine(line), out), _stepped)      # the machine as built, its declared outputs with it, and the output read
    return _CODE[spec]


def _final(spec, kind, size, parts, mk, M, cut):
    """THE LINE OVER THE CANDLES THE STORE CAN NO LONGER WRITE, THE SET'S VIEW OF ITS ONE TABLE (tables.py): a line's value for a name is a function of that name's candles and the machine's
    code, so it is made once on the machine and read by every process and every restart, whatever else a rebuild moved. Hand candles with no folder, and a reader behind the
    table, step for themselves. Kept here by what the set reads: its names' candles and who is in it, never the world's version nor who laid them. -> {ids, row, starts, ends, vals, member, after, key}."""
    fkey = (spec, kind, size, tuple(parts), cut, W.set_id(M))
    F = _FINAL.get(fkey)
    if F is not None:
        return F
    root = KEEP if KEEP is not None else (TB.ROOT if mk is W.matrix else None)
    read = None
    if root is not None and M.m:
        k = min(M.m, int(np.searchsorted(np.asarray(M.starts, dtype=np.int64), KP.keep_moment(XT.Calendar.xnys(), cut - 1), side="left")))
        read = TB.read((spec, str(size), tuple(parts), _line_code(spec)), M, lambda M_, start, begin, stop: _stepped(M_, spec, start, begin, stop), k, root)
    if read is not None:
        vals, after = read.vals, None
    else:
        vals, after = _stepped(M, spec)
    return _FINAL.put(fkey, {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64), "ends": np.asarray(M.ends, dtype=np.int64),
                             "vals": vals, "member": np.asarray(M.member, dtype=bool), "after": after, "read": read, "key": fkey, "final": fkey})


def _after(F):
    """Each member's machine after the final candles: the kept ones read when first needed."""
    if F["after"] is None:
        F["after"] = F["read"].after()
    return F["after"]


def _by_what_it_reads(fn):
    """KEPT BY WHAT IT READS (2026-11-04): a spec reaches `fn` as its expansion (indicators.resolve), so a key made from it can never serve what a
    changed saved line's old definition made."""
    @functools.wraps(fn)
    def read(spec, *a, **k):
        import indicators as I
        return fn(I.resolve(spec), *a, **k)
    return read


@_by_what_it_reads
def table(spec, kind, size, parts=_c.SESSION, matrix=None, upto=None, ids=None):
    """THE TABLE ANSWERS ONE NAME: `ids` a named list (world.matrix's) - those names' rows of the line's one table, the set's
    membership no part of the ask; the names asked are made and answered, the rest are not (a row reads its own name's candles alone).
    A PAST MOMENT READS NOTHING LIVE (2026-11-04: a run standing in 2019 stood minutes on today's feed): `upto`, the moment
    the reader reads up to - at or before the first candle the store can still write the final piece answers, no reply asked; the rest is read
    only when a moment past them is. None: all of it. THE SPEC OVER THE SET AT THE SIZE, the whole history as far as the data reaches, in two pieces (so a
    live tile's numbers never step the whole history again): the candles the store can no longer write, stepped once a final moment with each member's machine kept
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
    cut = W.final_cut(ds, first, size, parts, end)                          # the first candle the store can still write
    F = _final(spec, kind, size, parts, mk, mk(ds, kind, dq.FLOOR, size, first, cut, parts, ids=ids), cut)
    if end <= cut or (upto is not None and int(upto) <= cut):
        return F
    tkey = F["key"] + (id(mk), end) + tuple(_c.known_by(end))
    hit = _TABLES.get(tkey)
    if hit is not None:
        return hit
    R = mk(ds, kind, dq.FLOOR, size, cut, end, parts, ids=ids)          # the candles the store can still write, as far as the data reaches
    if not R.m:                                                         # nothing after the final candles: the table is the final piece's
        return _TABLES.put(tkey, dict(F, key=tkey))
    kept_after = _after(F)
    vals_r, _after_r = _stepped(R, spec, [kept_after[F["row"][t]] if t in F["row"] else None for t in R.ids])
    rmap = np.array([R.row.get(t, -1) for t in F["ids"]], dtype=np.int64)
    has = rmap >= 0
    vals_t, mem_t = np.full((len(F["ids"]), R.m), np.nan), np.zeros((len(F["ids"]), R.m), dtype=bool)
    if R.m:
        vals_t[has] = vals_r[rmap[has]]
        mem_t[has] = np.asarray(R.member, dtype=bool)[rmap[has]]
    hit = {"ids": F["ids"], "row": F["row"], "starts": np.concatenate([F["starts"], np.asarray(R.starts, dtype=np.int64)]),
           "ends": np.concatenate([F["ends"], np.asarray(R.ends, dtype=np.int64)]), "vals": F["vals"].with_tail(vals_t) if isinstance(F["vals"], TB.Rows) else np.hstack([F["vals"], vals_t]),
           "member": np.hstack([F["member"], mem_t]), "key": tkey, "final": F["final"]}
    return _TABLES.put(tkey, hit)


@_by_what_it_reads
def read_through(spec, kind, size, at, parts=_c.SESSION, matrix=None):
    """WHAT THE TABLE OF `spec` OVER THE SET `kind` AT `size` READ THROUGH THE CANDLE HOLDING THE MOMENT `at`, as one id (2026-12-16): the
    line's code (_line_code, its spec, the set, the size, the parts) and the set's cells and membership through that candle (world.set_id of the
    very matrix maker the table reads - the one handed in, or MATRIX, or the world's - from the world's first moment, every cell by its content).
    A table is STEPPED IN ORDER (_stepped: each member's machine fed one slot at a time, so its value at a slot is made of the cells through it;
    this module's rig holds it for every machine and saved line, rank's places and breadth's share are made slot by slot from those values), so
    the values of its candles begun before `at` are fixed by this: what a run read of a line made from the table (rank.record, breadth.record)
    is identified here, never by hashing the values again. COARSER than the values: a cell that moves another name's value moves it too. The
    candle holding `at` is read whole - its end where `at` lies inside it, `at` where it lies on its end: there the read is
    rule_strategy.Reads._read_column's own, the same matrix (world.matrix keeps it by its stretch) and the same set_id. Read once per
    making per (table, bound): every name's line at one moment asks the same (kept.making_memo)."""
    import kept as KP
    ds = dq._load()
    mk = matrix or MATRIX or W.matrix
    cal = XT.Calendar.xnys()
    s_ = XT.slot_at(cal, int(at) - 1, size, parts)
    b = int(at) if s_ is None or s_[1] <= int(at) else int(s_[1])
    memo = KP.making_memo()
    key = ("a table's read", spec, kind, str(size), tuple(parts), b, id(mk), repr(ds.get("mtime")))   # the world as loaded: a new one is a new read
    got = memo.get(key) if memo is not None else None
    if got is None:
        first = int(ds["matrix"]["starts"][0])
        h = hashlib.blake2b(repr((spec, kind, str(size), tuple(parts))).encode("utf-8"), digest_size=16)
        h.update(_line_code(spec).encode("utf-8"))
        h.update(W.set_id(mk(ds, kind, dq.FLOOR, size, first, max(first, b), parts)).encode("utf-8"))
        got = h.hexdigest()
        if memo is not None:
            memo[key] = got
    return got


def slot_at(T, b):
    """The index of the candle holding the moment b (the last begun before it), or None before the first."""
    j = int(np.searchsorted(T["starts"], int(b) - 1, side="right")) - 1
    return None if j < 0 else j


def _reached(spec, n, kind, size, b, parts, matrix):
    """THE COLUMN AT THE CANDLE HOLDING b, FROM THE n CANDLES THE LINE CAN REACH (2026-11-04: one column of net flow walked every name over every candle of its history, 36 s
    per window count, far past a pane's three seconds; indicators.reach says what a value can depend on): that stretch laid by the one cut, its members' machines stepped over it, the last column read. The candles are the
    whole table's, as far as the market's data reaches, so the numbers are its numbers - a rig holds them equal. A slot a name did not trade is no step to its line (indicators.Over), so
    a name with one inside the stretch reads back past it: its line is read from the cut's first slot (exact, and only for those names)."""
    ds = dq._load()
    cal = XT.Calendar.xnys()
    first = int(ds["matrix"]["starts"][0])
    end = XT.reach(cal, XT.now_ns(), size)
    b = min(int(b), end)
    if b > W.laid_through(ds, size):
        b = min(b, int(_c.known_by(b)[0]))                               # the candle the market's data reaches: the last one the whole table holds there
    if b <= first:
        return reading({}, {})
    last = XT.back(cal, b, 1, size, parts)
    a, z = max(first, XT.back(cal, b, n, size, parts)), min(XT.forward(cal, last, 1, size, parts), end)
    M = (matrix or MATRIX or W.matrix)(ds, kind, dq.FLOOR, size, a, z, parts)
    if not M.m:
        return reading({}, {})
    v, m = _stepped(M, spec)[0][:, -1], np.asarray(M.member)[:, -1]
    traded = np.isfinite(np.asarray(M.vals("c", 0, M.m, masked=False), dtype=np.float64))   # the candles each name traded over the stretch the line reaches
    full = traded if (I_mod().machine(I_mod().fact(spec)[0])[1] == "c" or "v" not in M.fields) else traded & np.isfinite(np.asarray(M.vals("v", 0, M.m, masked=False), dtype=np.float64))   # a candle every machine of the line steps on: its close, and its volume where the line reads whole candles
    past = [i for i in range(M.n) if a > first and m[i] and full[i, -1] and not full[i].all()]   # names whose line reaches past a slot with no value
    if past:
        M2 = (matrix or MATRIX or W.matrix)(ds, kind, dq.FLOOR, size, first, z, parts, ids=[M.ids[i] for i in past])
        v2 = _stepped(M2, spec)[0][:, -1]
        for i in past:
            v[i] = v2[M2.row[M.ids[i]]]
    vals, why = {}, {}
    for i, t in enumerate(M.ids):
        vals[t] = None if (not m[i] or np.isnan(v[i])) else float(v[i])
        if not m[i]:
            why[t] = NOT_IN_SET
        elif vals[t] is None:
            k = int(traded[i].sum())
            why[t] = NO_CANDLE if not traded[i, -1] else ("too few candles for its window of %d" % M.m) if k < M.m else ("its %d candles give the line no value" % M.m)
    return reading(vals, why)


def at(spec, kind, size, b, parts=_c.SESSION, matrix=None):
    """{id: the spec's value as of the candle holding b, or None} over the set's members on that candle's trading day: from the candles a line can reach when it can say (_reached), else its
    whole table. A rank in a universe (rank.py) is the ordering of its line's table - read here as a value too."""
    import indicators as I
    import rank as _rk
    spec = I.resolve(spec)
    if not _rk.is_spec(spec):
        n = I.reach(spec)
        if n is not None:
            return _reached(spec, n, kind, size, b, parts, matrix)
    return _table_at(spec, kind, size, b, parts, matrix)


def _table_at(spec, kind, size, b, parts=_c.SESSION, matrix=None):
    """The column at the candle holding b, read from the whole table."""
    import rank as _rk
    if _rk.is_spec(spec):
        R = _rk.table(spec, size, parts, matrix, upto=b)
        T = table(_rk.split(spec)[1], _rk.split(spec)[0], size, parts, matrix, upto=b)
        vals = R["rank"]
    else:
        T = table(spec, kind, size, parts, matrix, upto=b)
        vals = T["vals"]
    j = slot_at(T, b)
    if j is None:
        return reading({}, {})
    v, m = vals[:, j], T["member"][:, j]
    S = (matrix or MATRIX or W.matrix)(dq._load(), kind, dq.FLOOR, size, int(T["starts"][j]), int(T["ends"][j]), parts, ids=list(T["ids"]))   # the candle itself: who traded on it
    c = np.asarray(S.vals("c", 0, S.m, masked=False), dtype=np.float64)
    traded = {t: bool(S.m and np.isfinite(c[S.row[t], -1])) for t in S.ids}
    out, why = {}, {}
    for i, t in enumerate(T["ids"]):
        out[t] = None if (not m[i] or np.isnan(v[i])) else float(v[i])
        if not m[i]:
            why[t] = NOT_IN_SET
        elif out[t] is None:
            why[t] = NO_CANDLE if not traded.get(t) else ("its line has no value here to rank" if _rk.is_spec(spec) else "the line has no value from its candles so far")
    return reading(out, why)


def I_mod():
    import indicators as I
    return I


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
    want = [[np.nan, 11, 13, 15, 17, 19], [np.nan, 29, np.nan, 27, 25, 23], [np.nan, 12, 14.5, 16, 23, 30]]
    same = all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and abs(a - b) < 1e-12) for ra, rb in zip(sma, want) for a, b in zip(ra, rb))
    chk("A 'c' MACHINE OVER THE SET, STEPPED ON EACH NAME'S VALUES: SMA 2 of the last two closes - B's untraded slot 2 is a candle with no close, no step: none there, and at slot 3 the mean of 28 and 26 (the window reaching past it); none before two closes",
        same, sma.tolist())
    sma3 = _values(M, "sma:3")
    want3 = [[np.nan, np.nan, 12, 14, 16, 18], [np.nan, np.nan, np.nan, 28, 26, 24], [np.nan, np.nan, 40 / 3, 15, 62 / 3, 76 / 3]]
    chk("A RIGGED HOLE: B has no trade at slot 2, inside its life - SMA 3 of its line is the mean of its last 3 traded closes (30, 28, 26 at slot 3), speaks first at its 3rd traded candle (slot 3, never at slot 2 from the 2 values there), and carries nothing into the empty slot",
        all((np.isnan(a) and np.isnan(b)) or (not np.isnan(a) and abs(a - b) < 1e-12) for ra, rb in zip(sma3, want3) for a, b in zip(ra, rb)), sma3.tolist())
    dl = _values(M, "dollars")
    chk("A 'bar' MACHINE OVER THE SET: dollar volume = volume (shares -> millions) x VWAP, in $ millions: A's first candle 2 M shares x 10 = 20; B's untraded slot has none",
        abs(dl[0, 0] - 20.0) < 1e-9 and abs(dl[1, 1] - 56.0) < 1e-9 and np.isnan(dl[1, 2]) and abs(dl[1, 3] - 52.0) < 1e-9 and abs(dl[2, 5] - 60.0) < 1e-9, dl.tolist())
    sm = _values(M, "sum:2(dollars)")
    chk("A SUM OF THE LAST TWO VALUES: B's untraded slot 2 has no dollars - no step, none there - and at slot 3 its slot 1 and slot 3 (56 + 52); never counted as zero, never one of the two",
        np.isnan(sm[1, 2]) and abs(sm[1, 3] - 108.0) < 1e-9 and abs(sm[0, 1] - 44.0) < 1e-9, sm.tolist())
    global MATRIX
    load_was, laid_was, known_was = dq._load, W.laid_through, _c.known_by

    laid = []
    MATRIX = lambda ds, kind, floor, size, a, b, parts, ids=None: (laid.append((int(a), int(b))), mk(ds, kind, floor, size, a, b, parts, ids=ids))[1]   # the stretch asked, laid as world.matrix lays it
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0}
    ok1 = ok2 = False
    n1 = n1b = finals = finals_after = 0
    new = []
    try:
        _TABLES.clear()
        _FINAL.clear()
        col4 = _table_at("sma:2", "sp500", "1D", int(en_[4]))               # the candle holding the moment en_[4] - 1 ns = slot 4 (this hand world is off the calendar: the table's own reading; the reached one on the calendar's slots below)
        col0 = _table_at("sma:2", "sp500", "1D", int(st_[0]) + 1)
        chk("AT THE CURSOR: the column at the candle holding the moment, members alone (B is out of the set on slot 4), None before a value",
            col4["values"] == {"A": 17.0, "B": None, "C": 23.0} and col0["values"] == {"A": None, "B": None, "C": None} and _table_at("sma:2", "sp500", "1D", int(st_[0]))["values"] == {}, (col4, col0))
        refusals = []
        for vals_, why_ in (({"A": 1.0, "B": None}, {}), ({"A": 1.0}, {"A": NO_CANDLE})):
            try:
                reading(vals_, why_)
                refusals.append("taken")
            except RuntimeError as e_:
                refusals.append(str(e_))
        chk("ONE SHAPE FOR EVERY READING, REFUSED WHERE IT IS MADE: a name with no value and no reason, and a reason beside a value",
            "no reason for B" in refusals[0] and "a reason beside a value for A" in refusals[1], refusals)
        chk("A READING SAYS WHY IT HAS NO VALUE: B out of the set on slot 4 says so; at the first slot, every name traded, the line has no value from its candles yet",
            col4["why"] == {"B": NOT_IN_SET} and col0["why"] == {t: "the line has no value from its candles so far" for t in ("A", "B", "C")}, (col4["why"], col0["why"]))
        # THE TABLE STEPPED ON FROM THE FINAL CANDLES (2026-11-01): from the fourth slot the store can still write
        reply = ["the first reply"]
        W.laid_through = lambda ds_, size_: int(st_[3])
        _c.known_by = lambda t: (int(t), reply[0])
        _TABLES.clear()
        _FINAL.clear()
        laid.clear()
        whole = lambda spec: _values(mk(None, "sp500", None, "1D", 0, int(en_[-1]) + 1, None), spec)
        later = lambda: [x for x in laid if x[0] != int(st_[0])]               # the stretches asked after the final candles: a view of the final ones is asked each time, its stepping is what is once
        T1 = {s: table(s, "sp500", "1D")["vals"] for s in ("sma:2", "dollars", "sum:2(dollars)")}
        n1 = len(later())
        finals = len(_FINAL)
        table("sma:2", "sp500", "1D")
        n1b = len(later())
        ok1 = all(np.array_equal(T1[s], whole(s), equal_nan=True) for s in T1)
        F["c"][:, 5] += 1.0
        mk = W.hand(["A", "B", "C"], st_, en_, F, member)                 # THE NEXT REPLY IS A NEW WORLD (world.hand copies its arrays: an edit in place never reached the matrix)
        reply[0] = "the next reply"
        T2 = table("sma:2", "sp500", "1D")["vals"]
        new = later()[n1b:]
        finals_after = len(_FINAL)
        ok2 = np.array_equal(T2, whole("sma:2"), equal_nan=True) and not np.array_equal(T2, T1["sma:2"], equal_nan=True)
        F["c"][:, 5] -= 1.0
        mk = W.hand(["A", "B", "C"], st_, en_, F, member)
    finally:
        MATRIX = None
        dq._load, W.laid_through, _c.known_by = load_was, laid_was, known_was
        _TABLES.clear()
        _FINAL.clear()
    chk("THE TABLE STEPPED ON FROM THE FINAL CANDLES (2026-11-01): the candles the store can no longer write stepped once, each member's machine kept after them, the rest "
        "stepped on from copies - the same values as one stepping over the whole history (SMA 2, the dollar volume, a sum of it); asked again with the same reply: nothing laid; "
        "with the next reply: only the candles after the final ones laid again, the values the whole stepping's of the new data",
        ok1 and n1 == 3 and n1b == n1 and ok2 and len(new) == 1 and new[0][0] == int(st_[3]) and finals == 3 and finals_after == 3, (ok1, ok2, n1, n1b, new, finals, finals_after))
    # KEPT BY WHAT IT READS (2026-11-04): a saved line's name is its expansion in the table's key, on a hand store
    import json
    import lines as _sl
    import scratch
    from pathlib import Path
    hand = Path(scratch.folder(prefix="orchard-facts-")) / "lines.json"
    rec = lambda spec: {"spec": spec, "words": "hand", "holes": [{"hole": "n", "words": "candles", "usual": 2}]}
    hand.write_text(json.dumps({"lines": {"hand": rec("sum:{n}(dollars)")}, "removed": []}), encoding="utf-8")
    path_was = _sl.PATH
    MATRIX = lambda ds, kind, floor, size, a, b, parts, ids=None: mk(ds, kind, floor, size, a, b, parts, ids=ids)
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0}
    _sl.PATH = hand
    try:
        W.laid_through = lambda ds_, size_: int(en_[-1])
        _c.known_by = lambda t: (int(t), "the reply")
        _TABLES.clear()
        _FINAL.clear()
        T_named, T_plain = table("$hand:2", "sp500", "1D"), table("sum:2(dollars)", "sp500", "1D")
        col = _table_at("$hand:2", "sp500", "1D", int(en_[4]))
        hand.write_text(json.dumps({"lines": {"hand": rec("sum:{n}(volume)")}, "removed": []}), encoding="utf-8")
        T_changed = table("$hand:2", "sp500", "1D")
        chk("A SAVED LINE IN THE TABLE'S KEY: named or written it is one table, kept by its expansion; its definition changed, the key changes and the values are the new definition's - never the old table",
            T_named is T_plain and T_named["key"][0] == "sum:2(dollars)" and bool(col["values"]) and col == _table_at("sum:2(dollars)", "sp500", "1D", int(en_[4]))
            and T_changed["key"][0] == "sum:2(volume)" and T_changed is not T_named and not np.array_equal(T_changed["vals"], T_named["vals"], equal_nan=True),
            (T_named["key"][0], T_changed["key"][0]))
    finally:
        _sl.PATH = path_was
        MATRIX = None
        dq._load, W.laid_through, _c.known_by = load_was, laid_was, known_was
        _TABLES.clear()
        _FINAL.clear()
    # A LINE'S REACH AT THE CURSOR (2026-11-04): over a hand world on the calendar's own slots, every line at every candle, a moment inside the candle and the candle under way: the reached column is the whole table's
    import random
    cal_ = XT.Calendar.xnys()
    a_, b_ = XT.stretch(cal_, "2023-01-03", "2023-05-31")
    rng_ = random.Random(3)
    size_ = XT.size_named(1, "day")
    sl_ = XT.slots(cal_, a_, b_, size_, _c.SESSION)
    st_r, en_r = np.array([s_ for s_, _e in sl_], dtype=np.int64), np.array([e_ for _s, e_ in sl_], dtype=np.int64)
    ids_r = ["A", "B", "C", "D"]
    Fr = {f: np.full((4, len(sl_)), np.nan) for f in ("o", "h", "l", "c", "v", "vw")}
    px_r = [50.0, 20.0, 80.0, 10.0]
    for i_ in range(4):
        for j_ in range(len(sl_)):
            px_r[i_] *= 1 + rng_.uniform(-0.03, 0.03)
            if (i_ == 1 and rng_.random() < 0.2) or (i_ == 3 and j_ < 40):                  # B misses candles; D has no candles before the 41st
                continue
            hi_, lo_ = px_r[i_] * (1 + rng_.uniform(0, 0.02)), px_r[i_] * (1 - rng_.uniform(0, 0.02))
            if rng_.random() < 0.05:
                hi_ = lo_ = px_r[i_]
            Fr["o"][i_, j_], Fr["h"][i_, j_], Fr["l"][i_, j_], Fr["c"][i_, j_], Fr["v"][i_, j_], Fr["vw"][i_, j_] = px_r[i_], hi_, lo_, px_r[i_], rng_.uniform(1e6, 9e6), px_r[i_]
    mem_r = np.ones((4, len(sl_)), dtype=bool)
    mem_r[2, :30] = False                                                                  # C joins the set at the 31st candle: a mid-window joiner reads its own candles
    mem_r[0, 70:80] = False
    mk_r = W.hand(ids_r, st_r, en_r, Fr, mem_r)
    laid_r = []
    MATRIX = lambda ds, kind, floor, size, a, b, parts, ids=None: (laid_r.append((int(a), int(b))), mk_r(ds, kind, floor, size, a, b, parts, ids=ids))[1]
    dq._load = lambda: {"matrix": {"starts": st_r[:1]}, "mtime": 1}
    W.laid_through = lambda ds_, size_: int(st_r[-5])
    _c.known_by = lambda t: (min(int(t), int(en_r[-1])), "the reply")          # the market's data reaches the hand world's last candle, as it says of a day with nothing of it known
    lines_r = ["close", "dollars", "flow", "ibs", "sma:5", "sum:21(flow)", "sum:21(dollars)", "ret:21", "cmf:20", "close~%~sma:10", "sum:9(flow)~/~sum:9(dollars)", "sma:3(ret:5)", "sma:2(close~/~sma:3)~/~sma:6(close~/~sma:3)", "close~d", "sma:4~d"]
    moments_r = [int(e_) for e_ in en_r[::7]] + [int(en_r[-1]), int(st_r[20]) + 1, int(st_r[-1]) + 1, int(en_r[-1]) + 10 ** 12]
    diffs_r = []
    try:
        for s_ in lines_r:
            n_ = I_mod().reach(s_)
            for mom_ in moments_r:
                _TABLES.clear()
                _FINAL.clear()
                got_, T_ = _reached(s_, n_, "sp500", size_, mom_, _c.SESSION, None), table(s_, "sp500", size_)
                j_ = slot_at(T_, mom_)
                whole_ = {} if j_ is None else {t: (None if (not T_["member"][i, j_] or np.isnan(T_["vals"][i, j_])) else float(T_["vals"][i, j_])) for i, t in enumerate(T_["ids"])}
                for t in ids_r:
                    a0, b0 = got_["values"].get(t), whole_.get(t)
                    if (a0 is None) != (t in got_["why"]):
                        diffs_r.append((s_, mom_, t, "no value without its reason", got_["why"].get(t)))
                    if not ((a0 is None and b0 is None) or (a0 is not None and b0 is not None and abs(a0 - b0) < 1e-9)):
                        diffs_r.append((s_, mom_, t, a0, b0))
        laid_r.clear()
        at("sum:21(flow)", "sp500", size_, int(en_r[-1]))
        narrow = len(laid_r) >= 1 and XT.count(cal_, laid_r[0][0], laid_r[0][1], size_, _c.SESSION) == 21 and all(a_ == int(st_r[0]) for a_, _b in laid_r[1:])   # a name with a slot without a value inside it reads back past it: from the cut's first slot, for those names alone
        laid_r.clear()
        _TABLES.clear()
        _FINAL.clear()
        col_e = at("ema:5", "sp500", size_, int(en_r[-1]))
        whole_e = len(laid_r) >= 1 and laid_r[0][0] == int(st_r[0])
    finally:
        MATRIX = None
        dq._load, W.laid_through, _c.known_by = load_was, laid_was, known_was
        _TABLES.clear()
        _FINAL.clear()
    chk("A LINE READ AT THE CURSOR FROM THE CANDLES IT CAN REACH IS THE WHOLE TABLE'S COLUMN: %d lines at %d moments - a candle's end, inside a candle, the candle under way, past the data - a name with gaps, a late listing, a mid-window joiner, one out of the set for a while" % (len(lines_r), len(moments_r)), not diffs_r, diffs_r[:4])
    chk("... at reads exactly those candles (21 slots for net flow 21, and from the first slot for a name with an empty slot among them); a line with no reach reads its whole table", narrow and whole_e and col_e["values"], (narrow, whole_e, laid_r[:2]))
    import os as _os
    import subprocess as _sp
    _lc = _sp.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import facts; print(facts._line_code('sma:50'))" % str(Path(__file__).resolve().parent)], capture_output=True, text=True, env=dict(_os.environ, PYTHONHASHSEED="77"), timeout=120).stdout.strip()
    chk("A LINE'S TABLE IS KEPT BY ITS OWN MACHINE AS BUILT: another line another identity, another process the same", _line_code("sma:50") != _line_code("sma:20") and _line_code("sma:50") != _line_code("ema:50") and _lc == _line_code("sma:50"), _lc)
    # A LINE'S TABLE IS MADE ONCE AND KEPT BY WHAT IT READ (2026-11-04): hand candles on real slots of the one cut, a folder of their own, every value against one whole stepping of that moment's candles
    global KEEP
    import shutil
    import tables as _tb
    cal_r = XT.Calendar.xnys()
    slots_r = XT.slots(cal_r, 1704067200 * 10 ** 9, 1704067200 * 10 ** 9 + 60 * S, "1D", (True, True, True))[:30]
    st_r = np.array([s_ for s_, _e in slots_r], dtype=np.int64)
    en_r = np.array([e_ for _s, e_ in slots_r], dtype=np.int64)
    base = {f: np.ones((3, 30)) * 2e6 if f == "v" else 10.0 + np.arange(90, dtype=float).reshape(3, 30) for f in ("o", "h", "l", "c", "vw", "v")}
    keep_td = Path(scratch.folder(prefix="orchard-facts-kept-"))
    steps = {"n": 0}
    stepped_was = globals()["_stepped"]

    def counted(M_, spec_, start=None, begin=None, stop=None):
        stop_ = M_.m if stop is None else stop
        steps["n"] += sum(stop_ - (0 if begin is None else b_) for b_ in (begin if begin is not None else [0] * M_.n))
        return stepped_was(M_, spec_, start, begin, stop)

    def lay_world(ids, upto, moved=None):
        cells = {f: a[[["A", "B", "C", "D"].index(t_) if t_ != "D" else 0 for t_ in ids]].copy() for f, a in base.items()}
        for (t_, j_), v_ in (moved or {}).items():
            cells["c"][ids.index(t_), j_] = v_
        return W.hand(ids, st_r[:upto], en_r[:upto], cells, np.ones((len(ids), upto), dtype=bool))

    def ask_t(ids, upto, spec_="sma:3", moved=None, named=None):
        nonlocal_mk = lay_world(ids, upto, moved)
        W.laid_through = lambda ds_, size_: int(en_r[upto - 1])
        _c.known_by = lambda t: (int(t), "the reply")
        XT_now = XT.now_ns
        XT.now_ns = lambda: int(en_r[upto - 1])
        globals()["MATRIX"] = lambda ds_, kind_, floor_, size_, a_, b_, parts_, ids=None: nonlocal_mk(ds_, kind_, floor_, size_, a_, b_, parts_, ids=ids)
        dq._load = lambda: {"matrix": {"starts": st_r[:1]}, "mtime": ("a version", len(steps))}
        steps["n"] = 0
        try:
            T_ = table(spec_, "sp500", "1D", ids=named)
        finally:
            XT.now_ns = XT_now
        whole_ = stepped_was(nonlocal_mk(None, "sp500", None, "1D", int(st_r[0]), int(en_r[upto - 1]), None), I_resolve(spec_))[0]
        return T_, steps["n"], whole_

    def I_resolve(spec_):
        import indicators as I_
        return I_.resolve(spec_)

    def forget():
        _TABLES.clear()
        _FINAL.clear()
        _tb._HELD.clear()
    KEEP = keep_td
    globals()["_stepped"] = counted
    try:
        forget()
        T_a, n_a, W_a = ask_t(["A", "B", "C"], 20)
        forget()
        T_b, n_b, W_b = ask_t(["A", "B", "C"], 20)
        chk("A LINE'S TABLE IS MADE ONCE: the first making steps every candle; read back with nothing in memory it steps nothing and its values are the whole stepping's to the bit",
            n_a == 3 * 20 and n_b == 0 and np.array_equal(np.asarray(T_a["vals"]), W_a, equal_nan=True) and np.array_equal(np.asarray(T_b["vals"]), W_a, equal_nan=True), (n_a, n_b))
        _FINAL.clear()
        forget()
        T_one, n_one, W_one = ask_t(["A", "B", "C"], 20, spec_="ema:4", named=["B"])
        forget()
        T_set, n_set, _w_set = ask_t(["A", "B", "C"], 20, spec_="ema:4")
        chk("THE TABLE ANSWERS ONE NAME: asked for B alone it makes B's row alone (20 candles stepped), its values the whole stepping's; the set asked after makes the other two "
            "alone, and B reads the same row in both - the line's one table, the names asked made first and the rest when asked",
            n_one == 20 and T_one["ids"] == ["B"] and np.array_equal(np.asarray(T_one["vals"])[0], W_one[1], equal_nan=True) and n_set == 2 * 20
            and np.array_equal(np.asarray(T_set["vals"])[T_set["row"]["B"]], np.asarray(T_one["vals"])[0], equal_nan=True), (n_one, n_set, T_one["ids"]))
        _FINAL.clear()
        T_c, n_c, _w = ask_t(["A", "B", "C"], 20)
        chk("...A NEW WORLD WITH THE SAME CANDLES costs nothing: the world's version is no part of its key", n_c == 0 and T_c["key"][:6] == T_b["key"][:6], (n_c, T_c["key"], T_b["key"]))
        T_d, n_d, W_d = ask_t(["A", "B", "C"], 24)
        chk("...A NEW CANDLE steps on from the kept machines, never from the first candle, and the values are the whole stepping's", 0 < n_d < 3 * 24 and np.array_equal(np.asarray(T_d["vals"]), W_d, equal_nan=True), n_d)
        T_e, n_e, W_e = ask_t(["A", "B", "C"], 24, moved={("B", 2): 500.0})
        chk("...A FIXED OLD CANDLE re-steps that member alone, whole; its values change, the others' stand", n_e == 24 and np.array_equal(np.asarray(T_e["vals"]), W_e, equal_nan=True)
            and not np.array_equal(np.asarray(T_e["vals"])[1], np.asarray(T_d["vals"])[1], equal_nan=True) and np.array_equal(np.asarray(T_e["vals"])[0], np.asarray(T_d["vals"])[0], equal_nan=True), n_e)
        T_f, n_f, W_f = ask_t(["C", "A"], 24, moved=None)
        chk("...A SET IS A VIEW: other names in another order read the rows already there, nothing stepped", n_f == 0 and np.array_equal(np.asarray(T_f["vals"]), W_f, equal_nan=True) and T_f["ids"] == ["C", "A"], n_f)
        T_g, n_g, W_g = ask_t(["A", "B", "C"], 24, spec_="dollars", moved={("B", 2): 500.0})
        forget()
        T_h, n_h, W_h = ask_t(["A", "B", "C"], 24, spec_="dollars", moved={("B", 2): 500.0})
        chk("...a 'bar' machine survives the disk the same: its first making whole, read back nothing stepped, every value the whole stepping's", n_g == 3 * 24 and n_h == 0
            and np.array_equal(np.asarray(T_g["vals"]), W_g, equal_nan=True) and np.array_equal(np.asarray(T_h["vals"]), W_h, equal_nan=True), (n_g, n_h))
        with_tail = lay_world(["A", "B"], 24)
        globals()["MATRIX"] = lambda ds_, kind_, floor_, size_, a_, b_, parts_, ids=None: with_tail(ds_, kind_, floor_, size_, a_, b_, parts_, ids=ids)
        W.laid_through = lambda ds_, size_: int(en_r[19])
        now_was = XT.now_ns
        XT.now_ns = lambda: int(en_r[23])
        forget()
        steps["n"] = 0
        try:
            T_t = table("sma:3", "sp500", "1D")
        finally:
            XT.now_ns = now_was
        W_t = stepped_was(with_tail(None, "sp500", None, "1D", int(st_r[0]), int(en_r[23]), None), "sma:3")[0]
        chk("...THE CANDLES AFTER THE FINAL ONES step on from a kept machine read from the disk, with nothing in memory: the same values as one whole stepping", np.array_equal(np.asarray(T_t["vals"]), W_t, equal_nan=True) and steps["n"] > 0, steps["n"])
    finally:
        globals()["_stepped"] = stepped_was
        KEEP = None
        MATRIX = None
        dq._load, W.laid_through, _c.known_by = load_was, laid_was, known_was
        forget()
        shutil.rmtree(keep_td, ignore_errors=True)
    known_calls = []
    was_past = (dq._load, W.laid_through, _c.known_by)
    laid_past = []
    MATRIX = lambda ds, kind, floor, size, a, b, parts, ids=None: (laid_past.append((int(a), int(b))), mk(ds, kind, floor, size, a, b, parts, ids=ids))[1]
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64)}, "mtime": "past"}
    W.laid_through = lambda ds_, size_: int(st_[3])
    _c.known_by = lambda t: (known_calls.append(int(t)), (int(t), "a reply"))[1]
    now_was = XT.now_ns
    XT.now_ns = lambda: int(en_[5])
    try:
        _TABLES.clear()
        _FINAL.clear()
        past = table("sma:2", "sp500", "1D", upto=int(en_[1]))
        col_past = _table_at("sma:2", "sp500", "1D", int(en_[1]))
        n_past = (len(known_calls), len(laid_past))
        whole_now = table("sma:2", "sp500", "1D")
    finally:
        MATRIX = None
        dq._load, W.laid_through, _c.known_by = was_past
        XT.now_ns = now_was
        _TABLES.clear()
        _FINAL.clear()
    chk("A PAST MOMENT READS NOTHING LIVE: a table and a column read up to a moment before the first candle the store can still write ask no reply, with the same values there; asked whole it reads the reply and has the candles after them",
        n_past[0] == 0 and len(past["starts"]) == 3 and col_past["values"] == {"A": 11.0, "B": 29.0, "C": 12.0} and len(known_calls) >= 1 and whole_now["vals"].shape[1] > past["vals"].shape[1], (n_past, known_calls, laid_past, col_past))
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
    # A LINE'S VALUE AT A SLOT IS MADE FROM ITS CANDLES THROUGH THAT SLOT (the table's own claim, what a decision at a slot may read): every machine at its
    # usual numbers and every saved line, stepped by the table's maker over the candles cut at a slot, equals the whole stepping through that slot
    import indicators as I_c
    import lines as LN_c
    rng_c = np.random.default_rng(7)
    sl_c = XT.slots(cal_r, int(st_r[0]), int(st_r[0]) + 640 * S, size_, (True, True, True))
    st_c = np.array([a_ for a_, _b in sl_c], dtype=np.int64)
    en_c = np.array([b_ for _a, b_ in sl_c], dtype=np.int64)
    m_c = len(sl_c)
    c_c = 50.0 * np.exp(np.cumsum(rng_c.normal(0.0, 0.02, (4, m_c)), axis=1))
    o_c = c_c * np.exp(rng_c.normal(0.0, 0.005, (4, m_c)))
    cols_c = {"o": o_c, "h": np.maximum(o_c, c_c) * (1 + rng_c.uniform(0, 0.01, (4, m_c))), "l": np.minimum(o_c, c_c) * (1 - rng_c.uniform(0, 0.01, (4, m_c))),
              "c": c_c, "v": rng_c.uniform(1e6, 5e6, (4, m_c)), "vw": c_c * (1 + rng_c.normal(0, 0.002, (4, m_c))), "n": rng_c.integers(500, 5000, (4, m_c)).astype(float)}
    for f_ in cols_c:
        cols_c[f_][1, 37] = np.nan                                     # a slot with no trade
        cols_c[f_][2, :90] = np.nan                                    # a name listed late
    mk_c = W.hand(["A", "B", "C", "D"], st_c, en_c, cols_c, np.ones((4, m_c), dtype=bool), size=size_)
    whole_m = mk_c(None, "sp500", None, size_, int(st_c[0]), int(en_c[-1]), None)
    cuts = (1, 40, 91, 200, 201, m_c - 1)
    specs_c = [k_ + (":" + ",".join(str(p_[1]) for p_ in I_c.PARAMS[k_]) if I_c.PARAMS.get(k_) else "") for k_ in sorted(I_c.REGISTRY)] + [LN_c.usual(k_) for k_ in LN_c.table()]
    held_c, moved_c, untabled = [], {}, {}
    for spec_c in specs_c:
        try:
            whole_v = stepped_was(whole_m, I_c.resolve(spec_c))[0]
        except ValueError as ex:
            untabled[spec_c] = str(ex)[:90]
            continue
        bad_k = [k_ for k_ in cuts if not np.array_equal(stepped_was(mk_c(None, "sp500", None, size_, int(st_c[0]), int(st_c[k_]), None), I_c.resolve(spec_c))[0], whole_v[:, :k_], equal_nan=True)]
        if bad_k:
            moved_c[spec_c] = bad_k
        else:
            held_c.append(spec_c)
    peek = lambda M_: np.concatenate([np.asarray(M_.vals("c", 1, M_.m, masked=False)), np.full((M_.n, 1), np.nan)], axis=1) if M_.m else np.zeros((M_.n, 0))   # a line that reads the next candle
    peek_moved = [k_ for k_ in cuts if not np.array_equal(peek(mk_c(None, "sp500", None, size_, int(st_c[0]), int(st_c[k_]), None)), peek(whole_m)[:, :k_], equal_nan=True)]
    chk("A LINE'S VALUE AT A SLOT IS MADE FROM ITS CANDLES THROUGH THAT SLOT: every machine at its usual numbers and every saved line the table makes (%d), stepped over the candles cut at a slot - "
        "the first, before a late listing, at it, around a slot with no trade, the last - equals the whole stepping through it, and a line reading the next candle is caught at every cut; those the table refuses have no table form yet (%d)" % (len(held_c), len(untabled)),
        not moved_c and len(held_c) + len(untabled) == len(specs_c) and len(held_c) > len(untabled) and peek_moved == list(cuts), {"moved by a later candle": moved_c, "no table form yet": untabled, "a line reading the next candle, caught at": peek_moved})
    import breadth as BR_c
    import rank as RK_c
    mem_c = np.ones((4, m_c), dtype=bool)
    mem_c[0, 150:260] = False                                            # a member leaving and coming back
    mem_c[3, :30] = False                                                # one joining
    line_c = lambda M_, sp_: stepped_was(M_, I_c.resolve(sp_))[0]
    rank_w = RK_c._ranks(line_c(whole_m, "sma:50(dollars)"), mem_c)
    share_w = BR_c.share(line_c(whole_m, "close"), line_c(whole_m, "sma:20"), mem_c)
    floor_c = float(np.nanmedian(cols_c["c"][0] * cols_c["v"][0]))        # the name's own median dollars: in the floor and out of it over its history
    floor_w = W.floor_mask(cal_r, st_c, en_c, cols_c["c"][0], cols_c["v"][0], floor_c)
    kinds_moved = []
    for k_ in cuts:
        Mk = mk_c(None, "sp500", None, size_, int(st_c[0]), int(st_c[k_]), None)
        same_r = np.array_equal(RK_c._ranks(line_c(Mk, "sma:50(dollars)"), mem_c[:, :k_]), rank_w[:, :k_], equal_nan=True)
        same_b = np.array_equal(BR_c.share(line_c(Mk, "close"), line_c(Mk, "sma:20"), mem_c[:, :k_]), share_w[:k_], equal_nan=True)
        same_f = np.array_equal(W.floor_mask(cal_r, st_c[:k_], en_c[:k_], cols_c["c"][0][:k_], cols_c["v"][0][:k_], floor_c), floor_w[:k_])
        if not (same_r and same_b and same_f):
            kinds_moved.append((k_, {"rank": same_r, "breadth": same_b, "the liquidity floor": same_f}))
    chk("...A RANK, A BREADTH AND THE LIQUIDITY FLOOR OF MEMBERSHIP the same: each made from what the slot's members stood at through it - a member leaving and coming back, one joining - "
        "equals the whole history's through the cut (the floor both ways: a name in and out of it over the history)",
        not kinds_moved and bool(floor_w.any()) and not bool(floor_w.all()), {"moved": kinds_moved, "floor in": int(floor_w.sum()), "of": len(floor_w)})
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
