"""GROUP FACTS - WHAT A NAME'S GROUP SAYS, AT EVERY CANDLE (2026-10-23: a condition reads a metric of a subject - the ticker, its
basket or its cluster; a group's series is the group AS IT STANDS NOW, looked back). The grouping is groups.py's (the treemap's
own: a cluster of a window, a ranked box by a line, a sector), tagged '~g<recipe>'; the group a name belongs to at each slot of the cut is
groups.table. Five facts, each one number per name per candle, the one rule at every candle size:

  group~g<T>              THE GROUP'S LINE as it stands at the candle: the rebalanced path of the group's members (group_line's one rule -
                          at each candle's end the level times the mean of the members' close / previous close over the members priced at
                          both; fewer than two: the level stands), scaled to 100 at the candle it is read at; the bare line is 100 wherever
                          the group stepped at the candle, NaN where it did not
  gvalue~g<T>(line)       ITS GROUP'S VALUE OF A LINE at the candle, THE ONE SPELLING of every line a group takes (2026-11-04), by what the line measures (rules.group_take). A line of its own line's prices is read on the
                          group of this candle looked back, as far as the line reaches: gvalue~g<T>(sma:50) the SMA 50 of today's cluster's own path, gvalue~g<T>(close~%~sma:50) its distance from it, gvalue~g<T>(open) its open.
                          Any other line is its members' values at the candle: an amount's sum, a rate's mean
  rank~g<T>(line)         the name's place among ITS GROUP'S members by the line's value at the candle (1 = the largest; equals share the
                          better place; members without a value are not counted - the line as facts.table has it)
  grank~g<T>(line)        ITS GROUP'S place among the groups of the candle, by each group's members' values of the line taken as the line
                          says (rules.group_take, 2026-11-02: an amount's sum, a rate's mean), 1 = the largest
  breadth:n~g<T>          the share of its group's members whose close is above their own SMA n (breadth.share, the one definition);
                          NaN where fewer than two have one
  othersgeo~g<T>          THE GEOMETRIC AVERAGE OF THE OTHERS OF ITS GROUP as one continuous line for the name: at each candle the mean
  groupgeo~g<T>           log change of the names it was grouped with over that candle (its group at the slot before - known when the
                          candle began), less itself (othersgeo) or all of them (groupgeo), accumulated; a machine over it is the
                          engine's, stepped over the name's own series (_geo_of). TWO READINGS OF A GROUP THROUGH TIME STAND SIDE BY SIDE
                          FOR NOW: group~g and gvalue~g read the group as it stands at the candle, looked back (a value per candle, its
                          path that candle's own); othersgeo and groupgeo read the group each candle had, one line through time (the
                          preset's definition: group_line's others' line)
  The security the fact is read FOR is the source tag every line carries ('~s/1D', '~sNVDA@2018-01-02/1D'). NaN where the name has no
  group at the candle (groups.py says when: outside the set, among the root's atoms, no window behind the candle yet).

  split(spec) -> (name, grouping, inner) or None     is_spec(spec)      line_of(spec) -> (outers, base) as the engine feeds it: the outer
  machines of a rank, a group rank or a breadth are stepped by the engine over the fed series (as a universe's line); a machine over
  `group` stays inside the base (the path is per candle)
  table(spec, size, parts) -> {ids, row, starts, ends, vals}   columns(spec, size, name, t0, t1, parts)   records(spec, name)

Run: python group_facts.py (rigs on matrices built in memory)."""
import re
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
from memo import Memo
import groups as _g

NAMES = ("group", "gvalue", "rank", "grank", "breadth", "othersgeo", "groupgeo")
_TAG = r"~g([A-Za-z0-9_\-]+)"
_SPEC = re.compile(r"^(group|gvalue|rank|grank|breadth|othersgeo|groupgeo)(?::([1-9][0-9]*))?" + _TAG + r"(?:\((.+)\))?$")
_TABLES = Memo(8)                                 # the group facts' tables kept in memory per process (the newest) (memo.py: the request threads share it)


def split(spec):
    """('rank', grouping, 'sma:50(dollars)') for 'rank~g<T>(sma:50(dollars))'; ('breadth', grouping, 50); ('group', grouping, None); None when
    not a group fact; a wrong shape refused by name."""
    import indicators as I
    spec = I.resolve(spec)
    m = _SPEC.match(spec) if isinstance(spec, str) else None
    if m is None or I._parse(spec).sep is not None:              # two facts, a ratio of them: no fact
        return None
    name, n, t, inner = m.group(1), m.group(2), m.group(3), m.group(4)
    g = _g.of_tag("~g" + t)
    if name in ("rank", "grank"):
        if not inner or n:
            raise ValueError("a %s names the line it orders by: %s~g<grouping>(line)" % (name, name))
        if I.split_source(inner)[1:] != (None, None) or "~u" in inner or "~g" in inner:   # a source TAG (~s<id>, ~s/<size>), read by the one parser - the distance's '~%~sma' is no source (2026-10-30)
            raise ValueError("the line a %s orders by reads each member's own candles: %r names a source" % (name, inner))
        I.fact(inner)                                                          # one fact: a machine of several names the line it orders by
        return name, g, inner
    if name == "breadth":
        if inner or not n or int(n) < 2:
            raise ValueError("a group's breadth names its SMA's period: breadth:n~g<grouping>")
        return name, g, int(n)
    if name in GEO and (n or inner):
        raise ValueError("a group's geometric average names no line and no number: %s~g<grouping>" % name)
    if name == "group" and (n or inner):
        raise ValueError("a group's line is group~g<grouping>; another line of it is read as its value: gvalue~g<grouping>(sma:50)")
    if name == "gvalue":                                                       # ITS GROUP'S VALUE OF A LINE (2026-11-04, one head with the language): gvalue~g<T>(sum:63(flow)), its members' values at the candle, taken by what the line measures
        import rules as _rl
        if not inner or n:
            raise ValueError("a group's value names its line: gvalue~g<grouping>(line)")
        _rl.group_take(inner)                                                  # one a group cannot take: refused by name
        if inner == "close":
            raise ValueError("a group's close is its line: group~g<grouping>")
        if I.split_source(inner)[1:] != (None, None) or "~u" in inner or "~g" in inner:
            raise ValueError("the line a group takes reads each member's own candles: %s names a source" % I.spoken(inner))
        I.fact(inner)                                                          # one fact: a machine of several names the line its value reads
    return name, g, inner or None


def is_spec(spec):
    return split(spec) is not None


def line_of(spec):
    """(the outer machines outside in, the base the engine feeds) for a spec with a group tag, None otherwise: the machines over a fact are the engine's, stepped over the fed series as a universe's line is. A
    machine over the group's own line is refused: it is read inside its value, on the path of the candle read."""
    import indicators as I
    base = I.split_source(spec)[0] if isinstance(spec, str) else None
    if base is None or "~g" not in base:
        return None
    outers = []
    cur = base
    while True:
        if is_spec(cur):
            if outers and split(cur)[0] == "group":
                raise ValueError("a machine over a group's line is read inside its value: gvalue~g<grouping>(%s)" % outers[-1])
            return outers, cur
        o, i = I.split_of(cur)
        if i is None or I.split_ratio(cur) is not None:
            return None
        outers.append(o)
        cur = i


def _path_at(cur, prev, ok, rows, j, back):
    """THE PATH OF THESE MEMBERS AS IT STANDS AT CANDLE j, over the candles a reader reaches back from j (None: from the first): group_line's one rule from the step
    into the first candle read, scaled to 100 at the last candle known. NaN (an empty bar to a machine) where the group did not step, except the candle before its first step, where its level begins."""
    import group_line as _gl
    a = 0 if back is None else max(0, j - back + 1)
    first = max(a - 1, 0)
    eq = np.full(j - first + 1, np.nan)
    if j > first:
        mean = _gl._mean_ratio(cur[rows, first:j], prev[rows, first:j], ok[rows, first:j])
        valid = ~np.isnan(mean)
        if valid.any():
            eq[1:] = np.where(valid, 100.0 * np.cumprod(np.where(valid, np.nan_to_num(mean, nan=1.0), 1.0)), np.nan)
            begins = int(np.argmax(valid))
            if begins >= a - first and not (ok[rows, :first].sum(axis=0) >= 2).any():
                eq[begins] = 100.0
    eq = eq[a - first:]
    known = eq[~np.isnan(eq)]
    return eq / known[-1] * 100.0 if known.size else eq


def _group_line(line, g, size, parts):
    """name x slot: `line` read on each slot's group path, as far as it reaches, or 100 / NaN for the bare line (line None). Its open is the same path's: each candle's open, the level before x the mean of its
    members' open / close before, the close's own step; the line reads that series instead."""
    import facts as _f
    import group_line as _gl
    import indicators as I
    import world as W
    G = _g.table(g, size, parts)
    read_open = line is not None and I.bars_read(line) == {"open"}
    over = None if line is None else (re.sub(r"\bopen\b", "close", line) if read_open else line)
    back = I.reach(over or "close")
    ds = dq._load()
    mx = ds["matrix"]
    first = int(mx["starts"][0])
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = XT.reach(cal, now, size)                   # the moment the data reaches (exchange_time.reach, 2026-10-31)
    M = (_g.MATRIX or _f.MATRIX or W.matrix)(ds, g["set"], dq.FLOOR, size, first, reach, parts)
    if list(M.ids) != G["ids"] or M.m != len(G["ends"]):
        raise RuntimeError("the group table and the set's matrix disagree on names or slots")
    C = np.asarray(M.vals("c", 0, M.m, masked=False), dtype=np.float64)
    prev, cur = C[:, :-1], C[:, 1:]
    ok = (prev > 0) & (cur > 0)
    O1 = np.asarray(M.vals("o", 0, M.m, masked=False), dtype=np.float64)[:, 1:] if read_open else None
    grp = G["group"]
    out = np.full(C.shape, np.nan)
    import derivations as _dv
    for j in range(C.shape[1]):
        _dv.check()
        col = grp[:, j]
        for k in range(G["count"][j]):
            rows = np.nonzero(col == k)[0]
            if not len(rows):
                continue
            eq = _path_at(cur, prev, ok, rows, j, back + 1 if (read_open and back is not None) else back)
            if read_open:
                if len(eq) < 2:
                    continue
                first_ = j - len(eq) + 1
                opens = eq[:-1] * _gl._mean_ratio(O1[rows, first_:j], prev[rows, first_:j], (prev[rows, first_:j] > 0) & (O1[rows, first_:j] > 0))
                eq = opens if back is not None else np.concatenate([[np.nan], opens])
            if over is None:
                out[rows, j] = eq[-1]
                continue
            m_, kind, read = I.line_machine(over)
            v = None
            for x in eq:
                v = I._feed(m_, kind, {"c": None if x != x else float(x)})[read]
                if v is not None and v != v:
                    v = None
            if v is not None:
                out[rows, j] = float(v)
    return out


GEO = {"othersgeo": True, "groupgeo": False}       # THE GEOMETRIC AVERAGE OF A NAME'S GROUP AS A LINE: of its group less itself (True), of its whole group (False)


def _geo_of(g, size, parts, less):
    """name x slot: ONE CONTINUOUS LINE PER NAME - the accumulated mean log change over each candle of the names it was grouped with over
    that candle (its group at the slot before: the group known when the candle began, chosen at the close before), less itself when `less`;
    each counted where it has a candle there and a level before it (world.counted: its whole change since its last close enters there once;
    one with no candle is not counted - unknown is not zero). None counted: no step, the average holds. 100 x exp of the accumulation from the
    cut's first slot; a value where the name had a group over the candle with another member (any member, its whole group) holding a level by
    its end, else NaN. The same definition as a group's others' line (group_line._geo_steps, _mean_of), its membership the grouping's own at
    the slot before - so a slot's value reads nothing after its end, and the line never moves behind a later candle."""
    import facts as _f
    import world as W
    G = _g.table(g, size, parts)
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    reach = XT.reach(XT.Calendar.xnys(), XT.now_ns(), size)
    M = (_g.MATRIX or _f.MATRIX or W.matrix)(ds, g["set"], dq.FLOOR, size, first, reach, parts)
    if list(M.ids) != G["ids"] or M.m != len(G["ends"]):
        raise RuntimeError("the group table and the set's matrix disagree on names or slots")
    import group_line as _gl
    C = np.asarray(M.vals("c", 0, M.m, masked=False), dtype=np.float64)
    fi = _gl._ffill_index(C)
    with np.errstate(divide="ignore", invalid="ignore"):
        lev = np.log(np.where(fi >= 0, np.take_along_axis(C, np.maximum(fi, 0), axis=1), np.nan))
    grp = G["group"]
    n, m = C.shape
    acc = np.zeros(n)
    out = np.full((n, m), np.nan)
    import derivations as _dv
    for j in range(1, m):
        _dv.check()
        lab = grp[:, j - 1]
        inn = lab >= 0
        if not inn.any():
            continue
        K = int(lab.max()) + 1
        ok = W.counted(inn, C[:, j]) & ~np.isnan(lev[:, j - 1])
        d = np.where(ok, lev[:, j] - lev[:, j - 1], 0.0)
        S = np.bincount(lab[ok], weights=d[ok], minlength=K)
        N = np.bincount(lab[ok], minlength=K)
        lv = inn & ~np.isnan(lev[:, j])
        H = np.bincount(lab[lv], minlength=K)                          # the members holding a level by the candle's end, per group
        li = np.where(inn, lab, 0)
        cnt = N[li] - (ok if less else 0)
        step = np.where(inn & (cnt > 0), (S[li] - (d if less else 0.0)) / np.maximum(cnt, 1), 0.0)
        acc = acc + step
        has = inn & ((H[li] - (lv if less else 0)) > 0)
        out[has, j] = 100.0 * np.exp(acc[has])
    return out


def _within(vals, grp, count):
    """name x slot -> each name's place among its group's members with a value at the slot (1 = the largest; equals share the better place)."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        col, v = grp[:, j], vals[:, j]
        for k in range(count[j]):
            ok = (col == k) & ~np.isnan(v)
            if not ok.any():
                continue
            vk = v[ok]
            neg_sorted = np.sort(-vk)
            out[ok, j] = np.searchsorted(neg_sorted, -vk, side="left") + 1
    return out


def _taken(vals, grp, count, how):
    """name x slot -> its group's value at the slot, its members' values taken as the line says (rules.group_take: an amount's sum, a rate's mean); NaN for a name in no group or a group with no member valued."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        col, v = grp[:, j], vals[:, j]
        for k in range(count[j]):
            ok = (col == k) & ~np.isnan(v)
            if ok.any():
                out[col == k, j] = v[ok].sum() if how == "sum" else v[ok].mean()
    return out


def _among(vals, grp, count, how="mean"):
    """name x slot -> its group's place among the slot's groups by their members' values taken as the line says (rules.group_take: an
    amount's sum, a rate's mean - 2026-11-02), 1 = the largest; NaN for a group with no member valued."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        col, v = grp[:, j], vals[:, j]
        means = np.full(count[j], np.nan)
        for k in range(count[j]):
            ok = (col == k) & ~np.isnan(v)
            if ok.any():
                means[k] = v[ok].sum() if how == "sum" else v[ok].mean()
        have = ~np.isnan(means)
        if not have.any():
            continue
        neg_sorted = np.sort(-means[have])
        place = np.full(count[j], np.nan)
        place[have] = np.searchsorted(neg_sorted, -means[have], side="left") + 1
        for k in range(count[j]):
            if place[k] == place[k]:
                out[col == k, j] = place[k]
    return out


def _share(close, avg, grp, count):
    """name x slot -> the share of its group's members whose close is above their own SMA (breadth.share, the one definition), NaN where
    fewer than two have one."""
    import breadth as _br
    n, m = close.shape
    out = np.full((n, m), np.nan)
    for j in range(m):
        col = grp[:, j]
        for k in range(count[j]):
            rows = col == k
            if not rows.any():
                continue
            out[rows, j] = _br.share(close[:, j:j + 1], avg[:, j:j + 1], rows[:, None])[0]
    return out


def table(spec, size, parts=_c.SESSION):
    """THE FACT FOR EVERY NAME OF THE GROUPING'S SET AT EVERY CANDLE of `size`, the whole history, once per (spec, size, parts) per world."""
    import facts as _f
    import indicators as I
    spec = I.resolve(spec)                                                     # kept by what it reads: a changed saved line is another table
    reach = XT.reach(XT.Calendar.xnys(), XT.now_ns(), size)   # A TABLE IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): its tables read through that moment
    base = line_of(spec)
    if base is None:
        raise ValueError("not a group fact: %r" % (spec,))
    outers, base = base
    if outers:
        raise ValueError("%s: the machines over a %s are the engine's - ask for the base %r" % (spec, split(base)[0], base))
    name, g, inner = split(base)
    G = _g.table(g, size, parts)
    read = [G["key"]]                                                          # KEPT BY WHAT IT READS (2026-11-04): the grouping's and the lines' own identities, composed
    import rules as _rl
    own_line = name == "gvalue" and _rl.group_take(inner) == "line"            # a line of the group's own line: read on its path, as the bare line is
    if name in ("rank", "grank") or (name == "gvalue" and not own_line):
        T = _f.table(inner, g["set"], size, parts, _f.MATRIX)
        read.append(T["final"])
    elif name not in ("group",) + tuple(GEO) and not own_line:
        Tc, Ta = _f.table("close", g["set"], size, parts, _f.MATRIX), _f.table("sma:%d" % inner, g["set"], size, parts, _f.MATRIX)
        read += [Tc["final"], Ta["final"]]
    key = (spec, size, parts, tuple(read), id(_g.MATRIX), id(_f.MATRIX), reach)
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    if own_line:
        vals = _group_line(inner, g, size, parts)
    elif name == "gvalue":
        if T["ids"] != G["ids"]:
            raise RuntimeError("the group table and the line's table disagree on names")
        vals = _taken(np.where(T["member"], T["vals"], np.nan), G["group"], G["count"], _rl.group_take(inner))
    elif name == "group":
        vals = _group_line(None, g, size, parts)
    elif name in GEO:
        vals = _geo_of(g, size, parts, GEO[name])
    elif name in ("rank", "grank"):
        if T["ids"] != G["ids"]:
            raise RuntimeError("the group table and the line's table disagree on names")
        v = np.where(T["member"], T["vals"], np.nan)
        if name == "rank":
            vals = _within(v, G["group"], G["count"])
        else:
            vals = _among(v, G["group"], G["count"], "sum" if _rl.group_take(inner) == "sum" else "mean")   # an amount by the members' sum, a rate by their mean
    else:
        if Tc["ids"] != G["ids"]:
            raise RuntimeError("the group table and the close table disagree on names")
        vals = _share(Tc["vals"], Ta["vals"], G["group"], G["count"])
    hit = {"ids": G["ids"], "row": G["row"], "starts": G["starts"], "ends": G["ends"], "vals": vals}
    return _TABLES.put(key, hit)


def columns(spec, size, name, t0=None, t1=None, parts=_c.SESSION):
    """THE NAME'S FACT AT EACH CANDLE of `size` over [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the value alone."""
    import rank as _rk
    T = table(spec, size, parts)
    i = T["row"].get(name)
    starts, ends = T["starts"], T["ends"]
    if i is None:
        return _rk._closes_only(starts[:0], ends[:0], starts[:0].astype(np.float64))
    r = T["vals"][i]
    show = ~np.isnan(r)
    if t0 is not None:
        show &= starts >= int(t0)
    if t1 is not None:
        show &= starts < int(t1)
    return _rk._closes_only(starts[show], ends[show], r[show])


def candles(spec, size, name, t0=None, t1=None, eth="0"):
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(spec, size, name, t0, t1, parts), parts)


def records(spec, name):
    """THE ENGINE'S RECORDS OF THE NAME'S GROUP FACT: one per candle size the app has (candles.LineRecord), each exact to its size - the
    door reads the record of the size a rule names and no other."""
    import rank as _rk
    import rules as _rl
    import selection as _sel
    if line_of(spec) is None or line_of(spec)[0]:
        raise ValueError("the engine's records are of a group fact's base: %r" % (spec,))
    if isinstance(name, str) and name.startswith(_sel.GROUP_SIGN):
        raise ValueError(_rl.CIRCLE_NOT_IN_GROUP)
    cal = XT.Calendar.xnys()
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    make = lambda size: (lambda t0, t1: columns(spec, size, name, t0, t1, _c.SESSION))
    import world as _W
    return [_c.LineRecord(size, make(size), cal, first, exact=True) for size in reversed(_W.sizes_held()["name"])]


def _gf_said(f):
    """Does this refuse, in words?"""
    try:
        f()
    except ValueError as e:
        return bool(str(e))
    return False


def _gf_refused(spec):
    """A spec a group cannot take: refused in words, naming no spec."""
    try:
        split(spec)
    except ValueError as e:
        return "~g" not in str(e) or "group~g<grouping>" in str(e)
    return False


def _selftest():
    """Group facts by hand on a matrix built in memory and a hand tree: the group's line scaled to 100 at the candle read and SMA 2 of it
    by hand (the path of THIS candle's group); the rank inside the group and the group's rank among groups; the group's breadth; the
    engine's split (a machine over the group's line stays inside, over a rank it is the engine's); the refusals."""
    import facts as _f
    from indicators import line_machine as I_m
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    C = np.array([[10, 12, 14, 16, 18, 20], [30, 28, np.nan, 26, 24, 22], [11, 13, 16, 16, 30, 30], [5, 5, 5, 5, 5, 5], [1, 2, 3, 4, 5, 6]], dtype=float)
    member = np.ones((5, 6), dtype=bool)
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(6, dtype=np.int64) * S, np.arange(6, dtype=np.int64) * S + S
    ids = ["A", "B", "C", "D", "E"]
    F = {"o": C * 1.01, "c": C, "v": np.where(np.isnan(C), np.nan, 2e6), "vw": C.copy()}

    import world as _W
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    _g.MATRIX = _f.MATRIX = _W.hand(ids, st_, en_, F, member)            # the world's own matrix over the hand candles (world.hand)
    # the hand tree: {A, B} one node and {C, D} another before slot 3; from slot 3 {A, C, E} one node, B and D the root's own
    _g.TREE = lambda end_ns, ids_: ({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if end_ns < int(en_[3]) else {"A": "r.0", "C": "r.0", "E": "r.0"})
    g = {"g": "cluster", "set": "sp500", "window": 3, "res": "1D"}
    T = _g.tag(g)
    try:
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
        chk("THE SPEC: the four facts parsed, a machine over the group's line stays inside the base, a machine over a rank is the engine's",
            split("group" + T) == ("group", g, None) and split("rank" + T + "(ret:2)") == ("rank", g, "ret:2") and split("grank" + T + "(ret:1)") == ("grank", g, "ret:1")
            and split("breadth:2" + T) == ("breadth", g, 2) and line_of("gvalue" + T + "(sma:2)~s/1D") == ([], "gvalue" + T + "(sma:2)") and _gf_said(lambda: line_of("sma:2(group" + T + ")")) and _gf_refused("gvalue" + T + "(close)")
            and line_of("sma:2(rank" + T + "(ret:1))~s/1D") == (["sma:2"], "rank" + T + "(ret:1)") and line_of("sma:2") is None and split("sma:2") is None)
        L = table("group" + T, "1D")["vals"]
        Ts = table("gvalue" + T + "(volume)", "1D")["vals"]
        Tm = table("gvalue" + T + "(ibs)", "1D")["vals"]
        chk("A LINE THE GROUP TAKES FROM ITS MEMBERS, by what it measures: an amount their sum at the candle (A's group at slot 0: A and B's volume; E in no group there, none), a rate their mean; a line of its own closes goes outside the group's line, refused in words",
            np.isclose(Ts[0, 0], 4.0) and np.isclose(Ts[1, 0], 4.0) and np.isclose(Ts[2, 0], 4.0) and np.isnan(Ts[4, 0]) and np.isclose(Ts[0, 5], 6.0) and np.isnan(Ts[1, 5]) and _gf_refused("gvalue" + T + "(close)") and _gf_refused("gvalue" + T + "(atr:14)") and split("gvalue" + T + "(volume)") == ("gvalue", g, "volume"), (Ts[:, 0].tolist(), Ts[:, 5].tolist()))
        chk("THE GROUP'S LINE READ AT A CANDLE IS 100 WHERE THE GROUP STEPPED (two members priced at the candle and the one before), NaN where it did not - A and B at slot 2 (B untraded), the first candle (no step yet)",
            L[0, 1] == 100 and L[1, 1] == 100 and np.isnan(L[0, 2]) and np.isnan(L[1, 2]) and L[2, 2] == 100 and np.isnan(L[0, 0]) and np.isnan(L[4, 1]) and L[4, 4] == 100, L.tolist())
        S2 = table("gvalue" + T + "(sma:2)", "1D")["vals"]
        # A, C, E's group at slot 5: steps = mean(20/18, 30/30, 6/5) at 5 and mean(18/16, 30/16, 5/4) at 4 .. the path scaled to 100 at slot 5; SMA 2 = (path[4] + 100) / 2
        step5 = (20 / 18 + 30 / 30 + 6 / 5) / 3
        want = (100 / step5 + 100) / 2
        chk("SMA 2 OF THE GROUP'S LINE: the path of THIS candle's group (A, C, E at slot 5) scaled to 100 there, its average over the last two candles - by hand",
            abs(S2[0, 5] - want) < 1e-9 and abs(S2[2, 5] - want) < 1e-9 and abs(S2[4, 5] - want) < 1e-9 and np.isnan(S2[1, 5]) and np.isnan(S2[3, 5]), (S2[:, 5].tolist(), want))
        OP = table("gvalue" + T + "(open)", "1D")["vals"]
        o5 = sum(C[r_, 5] * 1.01 / C[r_, 4] for r_ in (0, 2, 4)) / 3
        chk("A GROUP'S OWN OPEN: on the path of THIS candle's group, scaled to 100 at its close: the level before x the mean of its members' open / close before - by hand", abs(OP[0, 5] - (100 / step5) * o5) < 1e-9 and abs(OP[4, 5] - OP[0, 5]) < 1e-12 and np.isnan(OP[1, 5]), (OP[:, 5].tolist(), (100 / step5) * o5))
        S3 = table("gvalue" + T + "(sma:3)", "1D")["vals"]
        step1 = (12 / 10 + 28 / 30) / 2
        chk("A CANDLE THE GROUP DID NOT STEP IS AN EMPTY BAR TO THE MACHINE: {A, B} at slot 2 (B untraded) has no line, and SMA 3 of it is the mean of the two candles it knows, slot 1's 100 and slot 0's before it - by hand, never the level carried over the empty one",
            np.isnan(L[0, 2]) and abs(S3[0, 2] - (100 / step1 + 100) / 2) < 1e-9 and abs(S3[1, 2] - (100 / step1 + 100) / 2) < 1e-9 and abs(S3[0, 2] - (100 / step1 + 200) / 3) > 0.5 and S2[0, 2] == 100, S3[:, 2].tolist())
        Cf = C
        pv, cu = Cf[:, :-1], Cf[:, 1:]
        okf = (pv > 0) & (cu > 0)
        for line in ("sma:2", "sma:3", "ret:1", "sma:2(ret:1)", "ema:2"):
            spec = "gvalue" + T + "(" + line + ")"
            read = table(spec, "1D")["vals"]
            ms = line.replace(")", "").split("(")
            G = _g.table(g, "1D", _c.SESSION)
            want = np.full(Cf.shape, np.nan)
            for j in range(6):
                for k in range(G["count"][j]):
                    rows = np.nonzero(G["group"][:, j] == k)[0]
                    v = None
                    chain = [I_m(o)[0::2] for o in reversed(ms)]
                    for x in _path_at(cu, pv, okf, rows, j, None):
                        v = None if x != x else float(x)
                        for m_, o_ in chain:
                            v = m_.step(v)[o_]
                    if v is not None:
                        want[rows, j] = v
            chk("A MACHINE OVER A GROUP'S LINE READS WHAT IT REACHES: " + line + " equal to the path from the group's first candle at every candle and member",
                np.array_equal(np.isnan(read), np.isnan(want)) and np.allclose(np.nan_to_num(read), np.nan_to_num(want), atol=1e-9, rtol=0), (read.tolist(), want.tolist()))
        rows_ = np.array([0, 2, 4])
        chk("WHAT A READER REACHES IS ALL THAT IS MADE: a reach of 2 at slot 5 is two candles, the path from the first six, the same two scaled to 100 at the slot",
            len(_path_at(cu, pv, okf, rows_, 5, 2)) == 2 and len(_path_at(cu, pv, okf, rows_, 5, None)) == 6 and np.allclose(_path_at(cu, pv, okf, rows_, 5, 2), _path_at(cu, pv, okf, rows_, 5, None)[-2:]))
        short = table("gvalue" + T + "(sma:3)", "1D")["vals"][0, 5]
        too_short = [(lambda m_o: m_o[0].step(float(x))[m_o[2]])(I_m("sma:3")) for x in _path_at(cu, pv, okf, rows_, 5, 2)][-1]
        chk("THE RIG CATCHES A FALSE REACH: SMA 3 read over two candles has no value where the true read has one", short == short and too_short is None, (short, too_short))
        RT = table("gvalue" + T + "(close~/~sma:2)", "1D")["vals"]
        DT = table("gvalue" + T + "(close~%~sma:2)", "1D")["vals"]
        NS = table("gvalue" + T + "(sma:2(ret:1))", "1D")["vals"]
        chk("ANY LINE OF ITS OWN CLOSES IS READ THE ONE WAY, ON THE PATH OF THIS CANDLE'S GROUP: a ratio, a distance and a nested machine by hand at slot 5 of {A, C, E}, each one number for its members",
            abs(RT[0, 5] - 100 / ((100 / step5 + 100) / 2)) < 1e-9 and abs(DT[0, 5] - (100 / ((100 / step5 + 100) / 2) - 1)) < 1e-9 and RT[2, 5] == RT[0, 5] and np.isnan(RT[1, 5]) and NS[0, 5] == NS[4, 5] and NS[0, 5] == NS[0, 5], (RT[:, 5].tolist(), DT[:, 5].tolist(), NS[:, 5].tolist()))
        R = table("rank" + T + "(dollars)", "1D")["vals"]
        chk("THE RANK INSIDE ITS GROUP by the dollars (the close at one volume): slot 0 - B (30) 1st and A (10) 2nd in theirs, C (11) 1st and D (5) 2nd in theirs, E none; slot 5 - C 30 1st, A 20 2nd, E 6 3rd",
            R[1, 0] == 1 and R[0, 0] == 2 and R[2, 0] == 1 and R[3, 0] == 2 and np.isnan(R[4, 0]) and R[2, 5] == 1 and R[0, 5] == 2 and R[4, 5] == 3 and np.isnan(R[1, 5]), R.tolist())
        GM = table("grank" + T + "(ret:1)", "1D")["vals"]
        chk("THE GROUP'S RANK AMONG GROUPS BY A RATE IS THEIR MEAN: slot 1 - {A, B} mean(12/10, 28/30) - 1 = 6.7 % is 2nd, {C, D} mean(13/11, 5/5) - 1 = 9.1 % is 1st", GM[0, 1] == 2 and GM[1, 1] == 2 and GM[2, 1] == 1 and GM[3, 1] == 1, GM[:, 1].tolist())
        GR = table("grank" + T + "(dollars)", "1D")["vals"]
        chk("THE GROUP'S RANK AMONG GROUPS by the dollars, added up (the close at one volume): slot 0 - {A, B} mean 20 is 1st, {C, D} mean 8 is 2nd; slot 5 one group, 1st",
            GR[0, 0] == 1 and GR[1, 0] == 1 and GR[2, 0] == 2 and GR[3, 0] == 2 and np.isnan(GR[4, 0]) and GR[0, 5] == 1 and GR[4, 5] == 1, GR.tolist())
        B2 = table("breadth:2" + T, "1D")["vals"]
        # slot 1: SMA 2 - A 11 (close 12 above), B 29 (28 below) -> {A, B} 0.5; C 12 (13 above), D 5 (5 not above) -> 0.5
        chk("THE GROUP'S BREADTH above own SMA 2 at slot 1: {A, B} one of two above = 0.5, {C, D} 0.5; E none (no group)",
            abs(B2[0, 1] - 0.5) < 1e-12 and abs(B2[1, 1] - 0.5) < 1e-12 and abs(B2[2, 1] - 0.5) < 1e-12 and np.isnan(B2[4, 1]), B2[:, 1].tolist())
        # THE GEOMETRIC AVERAGE OF A NAME'S GROUP IS ONE CONTINUOUS LINE: each candle's step over the names it was grouped with over it (its
        # group at the slot before); the tree's change at slot 3 is taken from slot 4; a name with no candle is not counted (B at slot 2), its
        # whole change since entering at its next one; no group over the candle, no value, and the accumulation holds (E before slot 4, B after)
        OG, GG = table("othersgeo" + T, g["res"])["vals"], table("groupgeo" + T, g["res"])["vals"]
        lg = np.log
        a4 = lg(26 / 30) + (lg(30 / 16) + lg(5 / 4)) / 2
        want_A = [None, 100 * 28 / 30, 100 * 28 / 30, 100 * 26 / 30, 100 * np.exp(a4), 100 * np.exp(a4 + (lg(30 / 30) + lg(6 / 5)) / 2)]
        want_E = [None, None, None, None, 100 * np.exp((lg(18 / 16) + lg(30 / 16)) / 2), 100 * np.exp((lg(18 / 16) + lg(30 / 16)) / 2 + (lg(20 / 18) + lg(30 / 30)) / 2)]
        want_B = [None, 120.0, 140.0, 160.0, None, None]
        same_ = lambda got_, want_: all((w_ is None and got_[k_] != got_[k_]) or (w_ is not None and abs(got_[k_] - w_) <= 1e-9 * abs(w_)) for k_, w_ in enumerate(want_))
        chk("THE OTHERS' GEOMETRIC AVERAGE OF A NAME'S GROUP IS ONE CONTINUOUS LINE, by hand: each candle's step over those it was grouped with at the slot before (the tree's change at slot 3 taken from slot 4), a name with no candle not counted and its whole change entering at its next, no group over the candle no value and the average holding",
            same_(OG[0], want_A) and same_(OG[4], want_E) and same_(OG[1], want_B) and abs(GG[0, 1] - 100 * np.exp((lg(12 / 10) + lg(28 / 30)) / 2)) < 1e-9 and abs(OG[3, 1] - 100 * 13 / 11) < 1e-9,
            (OG.tolist(), want_A, want_E, want_B))
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
        _g.MATRIX = _f.MATRIX = _W.hand(ids, st_[:4], en_[:4], {k_: v_[:, :4] for k_, v_ in F.items()}, member[:, :4])   # the world as of slot 3: nothing after it
        try:
            OG4, GG4 = table("othersgeo" + T, g["res"])["vals"], table("groupgeo" + T, g["res"])["vals"]
        finally:
            _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
            _g.MATRIX = _f.MATRIX = _W.hand(ids, st_, en_, F, member)
        chk("A LINE'S PAST NEVER MOVES: the geometric averages made with the world through slot 3 and again through slot 5 (the group changing after slot 3) - every value through slot 3 the same",
            OG4.shape[1] == 4 and np.array_equal(np.isnan(OG4), np.isnan(OG[:, :4])) and np.allclose(np.nan_to_num(OG4), np.nan_to_num(OG[:, :4]), rtol=0, atol=0)
            and np.array_equal(np.isnan(GG4), np.isnan(GG[:, :4])) and np.allclose(np.nan_to_num(GG4), np.nan_to_num(GG[:, :4]), rtol=0, atol=0), (OG4.tolist(), OG[:, :4].tolist()))
        chk("...a machine over it is the engine's, stepped over the name's own series; it names no line and no number",
            line_of("sma:2(othersgeo" + T + ")~s/1D") == (["sma:2"], "othersgeo" + T) and _refused(lambda: split("othersgeo" + T + "(close)"), "no line") and _refused(lambda: split("othersgeo:2" + T), "no line"))
        col = columns("rank" + T + "(close)", "1D", "A")
        chk("THE NAME'S COLUMNS: A's rank at each candle (first with C at slot 3, both close at 16), the valued ones alone, closes-only", col["c"].tolist() == [2, 2, 1, 1, 2, 2] and len(col["start"]) == 6, col["c"].tolist())
        chk("REFUSED, SAYING WHY: a rank without its line, a line naming a source, a breadth without its period, a machine over the group's line asked as a table with outers split",
            _refused(lambda: split("rank" + T), "names the line") and _refused(lambda: split("rank" + T + "(sma:2~s/1D)"), "own candles") and _refused(lambda: split("breadth" + T), "period")
            and _refused(lambda: table("sma:2(rank" + T + "(close))", "1D"), "engine's"))
    finally:
        _g.MATRIX = _f.MATRIX = None; _g.TREE = None
        dq._load = load_was
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
    print("group_facts: ALL PASS" if not fails else "group_facts: %d FAILED" % len(fails))
    return not fails


def _refused(fn, text=None):
    try:
        fn()
        return False
    except ValueError as ex:
        return text is None or text in str(ex)


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
