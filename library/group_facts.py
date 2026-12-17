"""GROUP FACTS - WHAT A NAME'S GROUP SAYS, AT EVERY CANDLE (a condition reads a metric of a subject - the ticker, its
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
  rank~g<T>(line)         the name's place among the names ITS GROUP holds at the candle's close (groups.held_at: the innermost circle
                          holding it, with every name it holds) by the line's value there (1 = the largest; equals share the better place;
                          members without a value are not counted - place_among, the one definition); the line any line a member can
                          read (member_line: its own, a group's fact read for it, another security's, a ratio of them, machines over any)
  placed~g<T>(line)       how many of them hold a place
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

NAMES = ("group", "gvalue", "rank", "placed", "grank", "breadth", "othersgeo", "groupgeo")
PLACES = ("rank", "placed")                        # A MEMBER'S PLACE AMONG THE NAMES ITS GROUP HOLDS, AND HOW MANY HOLD ONE: one owner (place_among), any line a member can read (member_line)
_TAG = r"~g([A-Za-z0-9_\-]+)"
_SPEC = re.compile(r"^(group|gvalue|rank|placed|grank|breadth|othersgeo|groupgeo)(?::([1-9][0-9]*))?" + _TAG + r"(?:\((.+)\))?$")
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
    if name in PLACES:
        if not inner or n:
            raise ValueError("a %s names the line it orders by: %s~g<grouping>(line)" % (name, name))
        member_line(inner)                                                     # any line a member can read: its own, a group's fact, another security's, a ratio of them, a machine over any - refused in words where none
        if name == "rank":                                                     # A RANK READS WHAT HAS NO SCALE: the one owner's word (rules.rank_refusal), here where the place is made
            import rules as _rl
            no = _rl.rank_refusal(inner)
            if no:
                raise ValueError(no)
        return name, g, inner
    if name == "grank":
        if not inner or n:
            raise ValueError("a %s names the line it orders by: %s~g<grouping>(line)" % (name, name))
        if I.split_source(inner)[1:] != (None, None) or "~u" in inner or "~g" in inner:   # a source TAG (~s<id>, ~s/<size>), read by the one parser - the distance's '~%~sma' is no source (2026-10-30)
            raise ValueError("the line a %s orders by reads each member's own candles: %r names a source" % (name, inner))
        I.fact(inner)                                                          # one fact: a machine of several names the line it orders by
        import rules as _rl
        no = _rl.rank_refusal(inner)                                           # A RANK READS WHAT HAS NO SCALE (the one owner's word)
        if no:
            raise ValueError(no)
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


def _plain(spec):
    """A line of a member's own candles alone: no group's or universe's fact, no other security, no size of its own - facts.table steps it."""
    import indicators as I
    return "~g" not in spec and "~u" not in spec and I.LINEAGE_RANK not in spec and I.split_source(spec)[1:] == (None, None) and I.securities(spec) == {None}


def member_line(spec):
    """THE LINE A PLACE ORDERS BY, BY WHERE EACH PART OF IT LIVES (the engine's own reading of a line for one name, rule_strategy.Sourced, made
    for every name of a set at once): ("own", spec) a line of the member's own candles; ("fact", spec) a group's fact read for it; ("urank",
    spec) its place in a universe; ("breadth", spec) a universe's breadth; ("sec", line, id) a line of another security; ("over", [machines
    inside out], part) machines stepped over a part's values; ("ratio", [machines inside out], a, b, distance). Every part reads the
    place's candles: a size of its own refused in words; a lifelong cluster's place is a cluster's, never a member's."""
    import indicators as I
    import rank as _rk
    if _plain(spec):
        I.fact(spec)                                                          # one fact: a machine of several names the line it orders by
        return ("own", spec)
    rt = I.split_ratio(spec)
    if rt is not None:
        sides = []
        for p_ in rt[1:]:
            m_ = I._OPERAND.match(p_)
            side = m_.group(1)
            if _plain(side):
                I.fact(p_)
                sides.append(("own", p_))
            else:
                sides.append(member_line(side))
        return ("ratio", list(reversed(rt[0])), sides[0], sides[1], I.ratio_sep(spec) == I.DIST_SEP)
    base, tk, sz = I.split_source(spec)
    if sz is not None:
        raise ValueError("the line a rank orders by reads the rank's candles: %s names a size of its own" % I.spoken(spec))
    if I.LINEAGE_RANK in spec:
        raise ValueError("a lifelong cluster's rank among its clustering's is a cluster's line, read for a cluster: a member has none")
    ul = I.universe_line(spec)
    if ul is not None:
        outers, b = ul
        if is_spec(b):
            part = ("fact", b)
        elif _rk.is_spec(b):
            part = ("urank", b)
        else:
            part = ("breadth", b)
        return ("over", list(reversed(outers)), part) if outers else part
    if tk is not None and _plain(base):
        I.fact(base)
        return ("sec", base, tk)
    raise ValueError("%s is no line a member can read" % I.spoken(spec))


def _member_reads(part, g, size, parts):
    """What a member line reads, by the identities of the tables it is made from (KEPT BY WHAT IT READS)."""
    import facts as _f
    import rank as _rk
    kind = part[0]
    if kind == "own":
        return [_f.table(part[1], g["set"], size, parts, _f.MATRIX)["final"]]
    if kind == "sec":
        return [_f.table(part[1], "full", size, parts, _f.MATRIX, ids=[part[2]])["key"]]
    if kind == "fact":
        return [table(part[1], size, parts)["key"]]
    if kind in ("urank", "breadth"):
        return [(kind, part[1])]
    if kind == "over":
        return _member_reads(part[2], g, size, parts)
    return _member_reads(part[2], g, size, parts) + _member_reads(part[3], g, size, parts)


def _member_vals(part, G, g, size, parts):
    """(has, val), name x slot over the grouping's names and slots: has - the part has a candle there for the name (a reading the engine
    steps); val - its value there (NaN: none yet). One rule with the engine (rule_strategy.Sourced): a member's own line where it traded, a
    fact where it has a value, another security where that one traded; a ratio where both sides have a candle, the one division
    (indicators.two_lines); machines over a part stepped over its candles alone, in order."""
    import facts as _f
    import indicators as I
    import rank as _rk
    n, m = len(G["ids"]), len(G["ends"])
    ends = np.asarray(G["ends"], dtype=np.int64)
    kind = part[0]

    def rows_of(T_ids, V, T_ends):
        """A table over its own names and slots laid on the grouping's (by id, by the slot's end): NaN where it has none."""
        out = np.full((n, m), np.nan)
        at = np.searchsorted(np.asarray(T_ends, dtype=np.int64), ends)
        ok = (at < len(T_ends)) & (np.asarray(T_ends, dtype=np.int64)[np.minimum(at, len(T_ends) - 1)] == ends) if len(T_ends) else np.zeros(m, dtype=bool)
        row = {t: i for i, t in enumerate(T_ids)}
        V = np.asarray(V, dtype=np.float64)
        for i, t in enumerate(G["ids"]):
            r_ = row.get(t)
            if r_ is not None:
                out[i, ok] = V[r_, at[ok]]
        return out
    if kind == "own":
        T = _f.table(part[1], g["set"], size, parts, _f.MATRIX)
        Tc = _f.table("close", g["set"], size, parts, _f.MATRIX)
        if T["ids"] != G["ids"] or Tc["ids"] != G["ids"]:
            raise RuntimeError("the group table and the line's table disagree on names")
        return ~np.isnan(np.asarray(Tc["vals"], dtype=np.float64)), np.asarray(T["vals"], dtype=np.float64)   # a candle of its own: the engine reads the name's own candles
    if kind == "sec":
        T = _f.table(part[1], "full", size, parts, _f.MATRIX, ids=[part[2]])
        Tc = _f.table("close", "full", size, parts, _f.MATRIX, ids=[part[2]])
        if part[2] not in T["row"] or part[2] not in Tc["row"]:
            raise ValueError("%s has no candles" % part[2])
        every = lambda X, k: np.repeat(np.asarray(X["vals"], dtype=np.float64)[X["row"][k]][None, :], n, axis=0)   # one security's line, read the same by every name
        return ~np.isnan(rows_of(G["ids"], every(Tc, part[2]), Tc["ends"])), rows_of(G["ids"], every(T, part[2]), T["ends"])
    if kind == "fact":
        F = table(part[1], size, parts)
        v = rows_of(F["ids"], F["vals"], F["ends"])
        return ~np.isnan(v), v
    if kind == "urank":
        R = _rk.table(part[1], size, parts)
        v = rows_of(R["ids"], R["rank"], R["ends"])
        return ~np.isnan(v), v
    if kind == "breadth":
        import breadth as _br
        B = _br.columns(part[1], size, parts=parts)
        v = rows_of(G["ids"], np.repeat(np.asarray(B["c"], dtype=np.float64)[None, :], n, axis=0), B["end"])   # the universe's one line, read the same by every name
        return ~np.isnan(v), v
    if kind == "over":
        has, val = _member_vals(part[2], G, g, size, parts)
        return has, _stepped_over(part[1], has, val)
    ha, va = _member_vals(part[2], G, g, size, parts)
    hb, vb = _member_vals(part[3], G, g, size, parts)
    has = ha & hb
    val = np.where(has, I.two_lines(va, vb, part[4]), np.nan)
    return has, (_stepped_over(part[1], has, val) if part[1] else val)


def _stepped_over(outers, has, val):
    """Machines (inside out) stepped over each name's readings in order, where it has one, by the one stepping (indicators.over: a reading
    with no value is no step) -> the last one's output there."""
    import indicators as I
    import derivations as _dv
    out = np.full(val.shape, np.nan)
    chain = I.outers_of(outers)
    for i in range(val.shape[0]):
        _dv.check()
        cols = np.flatnonzero(has[i])
        if not len(cols):
            continue
        got = I.over([(m_.copy(), r_) for m_, r_ in chain], val[i, cols].tolist())
        out[i, cols] = [np.nan if v is None else v for v in got]
    return out


def _path_at(cur, prev, ok, rows, j, back):
    """THE PATH OF THESE MEMBERS AS IT STANDS AT CANDLE j, over the candles holding the last `back` values a reader reaches (None: from the first): group_line's one rule from the step
    into the first candle read, scaled to 100 at the last candle known. NaN where the group did not step, except the candle before its first step, where its level begins: a candle with
    no value is no step to a machine (indicators.Over), so the stretch reaches past it until it holds `back` values, or the first candle."""
    a = 0 if back is None else max(0, j - back + 1)
    while True:
        eq = _path_from(cur, prev, ok, rows, j, a)
        short = 0 if back is None else back - int(np.count_nonzero(~np.isnan(eq)))
        if short <= 0 or a == 0:
            return eq
        a = max(0, a - short)


def _path_from(cur, prev, ok, rows, j, a):
    """The path of these members as it stands at candle j, over the candles from a (_path_at)."""
    import group_line as _gl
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
        for k, rows in enumerate(_g.held_at(G, j)):                     # every name the group holds; its value is the names' whose own group it is
            own = col == k
            if not len(rows) or not own.any():
                continue
            eq = _path_at(cur, prev, ok, rows, j, back + 1 if (read_open and back is not None) else back)
            if read_open:
                if len(eq) < 2:
                    continue
                first_ = j - len(eq) + 1
                opens = eq[:-1] * _gl._mean_ratio(O1[rows, first_:j], prev[rows, first_:j], (prev[rows, first_:j] > 0) & (O1[rows, first_:j] > 0))
                eq = opens if back is not None else np.concatenate([[np.nan], opens])
            if over is None:
                out[own, j] = eq[-1]
                continue
            v = I.line_values(over, eq.tolist())[-1]                       # the line stepped over the path's values (a candle the group did not step is no step)
            if v is not None:
                out[own, j] = float(v)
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
        held = _g.held_at(G, j - 1)                                       # every name each group holds (a circle holds the names of the circles inside it)
        K = len(held)
        pr = np.concatenate(held) if K else np.zeros(0, dtype=np.int64)
        pk = np.repeat(np.arange(K), [len(x) for x in held])
        ok = W.counted(inn, C[:, j]) & ~np.isnan(lev[:, j - 1])
        d = np.where(ok, lev[:, j] - lev[:, j - 1], 0.0)
        S = np.bincount(pk[ok[pr]], weights=d[pr][ok[pr]], minlength=K)
        N = np.bincount(pk[ok[pr]], minlength=K)
        lv = inn & ~np.isnan(lev[:, j])
        H = np.bincount(pk[lv[pr]], minlength=K)                       # the members holding a level by the candle's end, per group
        li = np.where(inn, lab, 0)
        cnt = N[li] - (ok if less else 0)
        step = np.where(inn & (cnt > 0), (S[li] - (d if less else 0.0)) / np.maximum(cnt, 1), 0.0)
        acc = acc + step
        has = inn & ((H[li] - (lv if less else 0)) > 0)
        out[has, j] = 100.0 * np.exp(acc[has])
    return out


_BASE_HEAD = re.compile(r"(?:%s)(?::[1-9][0-9]*)?%s" % ("|".join(NAMES), _TAG))


def bases_in(spec):
    """THE GROUP FACTS A LINE READS, each its base as split() reads it ('othersgeo~g<T>', 'rank~g<T>(ret:21)'), in the order written - a ratio's sides, the line under a machine, at any depth."""
    import indicators as I
    s = I.resolve(spec)
    out, k = [], 0
    while True:
        m = _BASE_HEAD.search(s, k)
        if m is None:
            return out
        end, depth = m.end(), 0
        if end < len(s) and s[end] == "(":                                      # its line, to its own closing parenthesis
            for q in range(end, len(s)):
                depth += {"(": 1, ")": -1}.get(s[q], 0)
                if depth == 0:
                    end = q + 1
                    break
        base = s[m.start():end]
        if split(base) is not None and base not in out:
            out.append(base)
        k = m.end()


def read_by(base, size, name, ats, parts=_c.SESSION):
    """A LINE AGAINST ITS GROUP SAYS THE GROUP IT READ: at each moment of `ats` (epoch-ms, the moment a chart candle is read through), the names the
    name's group fact read there - from the one owner of a group's names (groups.held_at) and the slot the fact reads: a place, a group's value or
    its line read the group chosen at the slot's close, a step over a candle (the others' average) the group chosen when it began (_geo_of); the
    others' average reads the group less the name itself. Runs [{"i": the first moment's index, "n": how many, "ids": the names}], a new run where
    the names change."""
    fname, g, _inner = split(base)
    G = _g.table(g, size, parts)
    i = G["row"].get(name)
    ends = np.asarray(G["ends"], dtype=np.int64) // 1_000_000
    back = 1 if fname in GEO else 0
    less = GEO.get(fname, False)
    out, prev = [], None
    for k, at in enumerate(ats):
        j = int(np.searchsorted(ends, int(at), side="right")) - 1 - back       # the slot known by then, and the group it read
        rows = ()
        if i is not None and j >= 0:
            lab = int(G["group"][i, j])
            if lab >= 0:
                rows = tuple(int(r) for r in _g.held_at(G, j)[lab] if not (less and int(r) == i))
        if rows != prev:
            out.append({"i": k, "n": len(rows), "ids": [G["ids"][r] for r in rows]})
            prev = rows
    return out


ENDS = ("top", "bottom")                           # the two ends one line of places is read from
END_SIGN = "bottom|"                               # a place's series from the bottom, on the door (end_series)


def place_among(v, groups=None, end="top"):
    """A PLACE AMONG A GROUP'S MEMBERS - THE ONE DEFINITION, read on a name's chart (rank~g, placed~g), inside each on a group's chart
    (group_line.each) and by a holding's leg: `v` the members' values of the line at one candle (NaN: no value), `groups` the group each
    entry is placed in (None: one group; a name held by several circles is an entry in each), `end` the end the places are counted from ->
    (each entry's place - from the top 1 + the count of its group's members whose value is larger, from the bottom 1 + the count whose
    value is smaller; equals share the better place at that end: 1, 2, 2, 4; NaN where it has no value: unknown, at neither end - and per
    entry the count of those placed in its group). One line of places read from either end: the same sort, the order turned. Every group of
    a candle at once: one sort."""
    if end not in ENDS:
        raise ValueError("a rank is counted from the top or from the bottom: %r" % (end,))
    v = np.asarray(v, dtype=np.float64)
    lab = np.zeros(len(v), dtype=np.int64) if groups is None else np.asarray(groups, dtype=np.int64)
    out = np.full(v.shape, np.nan)
    have = np.flatnonzero(~np.isnan(v))
    if not len(have):
        return out, np.zeros(len(v), dtype=np.int64)
    L, N = lab[have], (-v[have] if end == "top" else v[have])
    o = np.lexsort((N, L))
    Ls, Ns = L[o], N[o]
    i = np.arange(len(o))
    first_of_group = np.r_[True, Ls[1:] != Ls[:-1]]
    first_of_value = first_of_group | np.r_[True, Ns[1:] != Ns[:-1]]
    at = np.empty(len(o))
    at[o] = np.maximum.accumulate(np.where(first_of_value, i, 0)) - np.maximum.accumulate(np.where(first_of_group, i, 0)) + 1
    out[have] = at
    return out, np.bincount(L, minlength=int(lab.max()) + 1 if len(lab) else 0)[lab]


def extreme_among(v, end="top"):
    """THE HIGHEST OR THE LOWEST AMONG A GROUP'S MEMBERS - THE ONE DEFINITION, beside the place (place_among: the member whose place is 1 from
    that end): `v` the members' values of a line at one candle, already only the members the group holds at that close (NaN: no value) -> the
    largest value from the top, the smallest from the bottom; NaN where no member has one: unknown, never 0. A member with no value is not
    counted."""
    if end not in ENDS:
        raise ValueError("the highest or the lowest among the members: %r" % (end,))
    v = np.asarray(v, dtype=np.float64)
    have = v[~np.isnan(v)]
    if not len(have):
        return np.nan
    return float(have.max() if end == "top" else have.min())


def _within(vals, G, count=False):
    """name x slot -> {end: each name's place among the names its group holds with a value at the slot, from that end (place_among)}, or -
    count - how many of them hold a place; NaN where it has no group, or no value (a place) or no member valued (a count)."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    bot = np.full((n, m), np.nan)
    grp = G["group"]
    import derivations as _dv
    for j in range(m):
        _dv.check()
        held = _g.held_at(G, j)
        if not held:
            continue
        pr = np.concatenate(held)                                    # every (name, group holding it) of the slot
        pk = np.repeat(np.arange(len(held)), [len(x) for x in held])
        at, placed = place_among(vals[pr, j], pk)
        mine = pk == grp[pr, j]                                      # a name's entry in its own group (the innermost circle holding it)
        rows = pr[mine]
        if count:
            out[rows, j] = np.where(placed[mine] > 0, placed[mine], np.nan)
        else:
            out[rows, j] = at[mine]
            bot[rows, j] = place_among(vals[pr, j], pk, end="bottom")[0][mine]
    return out if count else {"top": out, "bottom": bot}


def _taken(vals, G, how):
    """name x slot -> its group's value at the slot, the values of the names it holds taken as the line says (rules.group_take: an amount's sum, a rate's mean); NaN for a name in no group or a group with no member valued."""
    n, m = vals.shape
    out = np.full((n, m), np.nan)
    grp = G["group"]
    for j in range(m):
        col, v = grp[:, j], vals[:, j]
        for k, rows in enumerate(_g.held_at(G, j)):
            vk = v[rows]
            ok = ~np.isnan(vk)
            if ok.any():
                out[col == k, j] = vk[ok].sum() if how == "sum" else vk[ok].mean()
    return out


def _among(vals, G, how="mean"):
    """name x slot -> its group's place among the slot's groups - the groups the grouping gives its names there - by the values of the
    names each holds taken as the line says (rules.group_take: an amount's sum, as the group's amount is its members' together; a rate's mean), from each end ->
    {end: name x slot}; NaN for a group with no member valued."""
    n, m = vals.shape
    out = {e: np.full((n, m), np.nan) for e in ENDS}
    grp = G["group"]
    for j in range(m):
        col, v = grp[:, j], vals[:, j]
        held = _g.held_at(G, j)
        given = sorted(set(int(k) for k in col if k >= 0))
        means = np.full(len(given), np.nan)
        for x, k in enumerate(given):
            vk = v[held[k]]
            ok = ~np.isnan(vk)
            if ok.any():
                means[x] = vk[ok].sum() if how == "sum" else vk[ok].mean()
        for e in ENDS:
            at, _placed = place_among(means, end=e)
            for x, k in enumerate(given):
                if at[x] == at[x]:
                    out[e][col == k, j] = at[x]
    return out


def _share(close, avg, G):
    """name x slot -> the share of the names its group holds whose close is above their own SMA (breadth.share, the one definition), NaN where
    fewer than two have one."""
    import breadth as _br
    n, m = close.shape
    out = np.full((n, m), np.nan)
    grp = G["group"]
    for j in range(m):
        col = grp[:, j]
        for k, rows in enumerate(_g.held_at(G, j)):
            own = col == k
            if not own.any():
                continue
            hold = np.zeros(n, dtype=bool)
            hold[rows] = True
            out[own, j] = _br.share(close[:, j:j + 1], avg[:, j:j + 1], hold[:, None])[0]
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
    part = member_line(inner) if name in PLACES and not _plain(inner) else None   # a place by a line that lives beyond the member's own candles
    if part is not None:
        read += _member_reads(part, g, size, parts)
    elif name in PLACES + ("grank",) or (name == "gvalue" and not own_line):
        T = _f.table(inner, g["set"], size, parts, _f.MATRIX)
        read.append(T["final"])
    elif name not in ("group",) + tuple(GEO) and not own_line:
        Tc, Ta = _f.table("close", g["set"], size, parts, _f.MATRIX), _f.table("sma:%d" % inner, g["set"], size, parts, _f.MATRIX)
        read += [Tc["final"], Ta["final"]]
    key = (spec, size, parts, tuple(read), id(_g.MATRIX), id(_f.MATRIX), reach)
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    import derivations as _dv
    with _dv.one_build(("group_facts", key)):                                 # ONE BUILD PER KEY (derivations.one_build): the asks of one table wait for the one making it, never make it again beside it
        hit = _TABLES.get(key)
        if hit is not None:
            return hit
        if own_line:
            vals = _group_line(inner, g, size, parts)
        elif name == "gvalue":
            if T["ids"] != G["ids"]:
                raise RuntimeError("the group table and the line's table disagree on names")
            vals = _taken(np.asarray(T["vals"], dtype=np.float64), G, _rl.group_take(inner))   # WHO IS A MEMBER IS THE GROUP TABLE'S (held_at): a circle holds the names in the set at its tree's moment, until it re-forms
        elif name == "group":
            vals = _group_line(None, g, size, parts)
        elif name in GEO:
            vals = _geo_of(g, size, parts, GEO[name])
        elif name in PLACES + ("grank",):
            if part is not None:
                has, val = _member_vals(part, G, g, size, parts)
                v = np.where(has, val, np.nan)
            else:
                if T["ids"] != G["ids"]:
                    raise RuntimeError("the group table and the line's table disagree on names")
                v = np.asarray(T["vals"], dtype=np.float64)                      # WHO IS A MEMBER IS THE GROUP TABLE'S (held_at), never the set's day beside it: a name that left the set mid-period is held by its circle until it re-forms
            if name == "placed":
                vals = _within(v, G, count=True)
            else:                                                            # A PLACE IS ONE LINE READ FROM EITHER END: its table holds both
                ends = _within(v, G) if name == "rank" else _among(v, G, "sum" if _rl.group_take(inner) == "sum" else "mean")   # an amount by the members' sum, a rate by their mean
                vals, bottom = ends["top"], ends["bottom"]
        else:
            if Tc["ids"] != G["ids"]:
                raise RuntimeError("the group table and the close table disagree on names")
            vals = _share(Tc["vals"], Ta["vals"], G)
        hit = {"ids": G["ids"], "row": G["row"], "starts": G["starts"], "ends": G["ends"], "vals": vals, "key": key}
        if name in ("rank", "grank"):
            hit["bottom"] = bottom
        return _TABLES.put(key, hit)


def columns(spec, size, name, t0=None, t1=None, parts=_c.SESSION, end="top"):
    """THE NAME'S FACT AT EACH CANDLE of `size` over [t0, t1) (nanoseconds; None open) as columns {start, end, c} - the value alone; a
    place's from the end named."""
    import rank as _rk
    T = table(spec, size, parts)
    i = T["row"].get(name)
    starts, ends = T["starts"], T["ends"]
    if end != "top" and "bottom" not in T:
        raise ValueError("only a rank is read from the bottom: %r" % (spec,))
    if i is None:
        return _rk._closes_only(starts[:0], ends[:0], starts[:0].astype(np.float64))
    r = T["vals" if end == "top" else "bottom"][i]
    show = ~np.isnan(r)
    if t0 is not None:
        show &= starts >= int(t0)
    if t1 is not None:
        show &= starts < int(t1)
    return _rk._closes_only(starts[show], ends[show], r[show])


def candles(spec, size, name, t0=None, t1=None, eth="0"):
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(spec, size, name, t0, t1, parts), parts, t1)


def records(spec, name, end="top"):
    """THE ENGINE'S RECORDS OF THE NAME'S GROUP FACT: one per candle size the app has (candles.LineRecord), each exact to its size - the
    door reads the record of the size a rule names and no other; a place's from the end named (its series is read_as(the spec, end))."""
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
    make = lambda size: (lambda t0, t1: columns(spec, size, name, t0, t1, _c.SESSION, end))
    import world as _W
    return [_c.LineRecord(size, make(size), cal, first, exact=True) for size in reversed(_W.sizes_held()["name"])]


def end_series(name, end):
    """THE SERIES A PLACE IS READ AS FROM AN END, on the door: the chip's own name from the top, the name behind the end's sign from the
    bottom - one chip, its table holding both ends, each end a series of its own."""
    if end not in ENDS:
        raise ValueError("a rank is counted from the top or from the bottom: %r" % (end,))
    return name if end == "top" else END_SIGN + name


def series_end(name):
    """A door series' name -> (the chip's own name, the end it reads)."""
    if isinstance(name, str) and name.startswith(END_SIGN):
        return name[len(END_SIGN):], "bottom"
    return name, "top"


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
    _g.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if end_ns < int(en_[3]) else {"A": "r.0", "C": "r.0", "E": "r.0"})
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
        chk("A CANDLE THE GROUP DID NOT STEP IS NO STEP TO A MACHINE (indicators.Over): {A, B} at slot 2 (B untraded) has no line, and no SMA 2 or 3 of it either - none where the line has none, never the level carried over the empty candle nor a mean of fewer values",
            np.isnan(L[0, 2]) and np.isnan(S3[0, 2]) and np.isnan(S3[1, 2]) and np.isnan(S2[0, 2]) and np.isnan(S2[1, 2]) and step1 > 0, (S3[:, 2].tolist(), S2[:, 2].tolist()))
        cuh, pvh = C[:, 1:], C[:, :-1]
        okh = (pvh > 0) & (cuh > 0)
        whole_h = _path_at(cuh, pvh, okh, np.array([0, 1]), 4, None)
        reach_h = _path_at(cuh, pvh, okh, np.array([0, 1]), 4, 2)
        chk("A READER REACHES BACK PAST A CANDLE WITH NO VALUE: {A, B}'s path as it stands at slot 4 (no step at 2 or 3: B untraded, then no close before) read for a reach of 2 holds two values, slot 1's and slot 4's, the same as the whole path's last two",
            int(np.count_nonzero(~np.isnan(reach_h))) == 2 and np.allclose(reach_h[~np.isnan(reach_h)], whole_h[~np.isnan(whole_h)][-2:]) and len(reach_h) == 4, (reach_h.tolist(), whole_h.tolist()))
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
        col = columns("rank" + T + "(dollars)", "1D", "A")
        chk("THE NAME'S COLUMNS: A's rank at each candle (first with C at slot 3, both close at 16), the valued ones alone, closes-only", col["c"].tolist() == [2, 2, 1, 1, 2, 2] and len(col["start"]) == 6, col["c"].tolist())
        chk("REFUSED, SAYING WHY: a rank without its line, a line of a size of its own, a breadth without its period, a machine over the group's line asked as a table with outers split",
            _refused(lambda: split("rank" + T), "names the line") and _refused(lambda: split("rank" + T + "(sma:2~s/1D)"), "size of its own") and _refused(lambda: split("breadth" + T), "period")
            and _refused(lambda: table("sma:2(rank" + T + "(dollars))", "1D"), "engine's"))
    finally:
        _g.MATRIX = _f.MATRIX = None; _g.TREE = None
        dq._load = load_was
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
    _places_rig(chk)
    _scale_rig(chk)
    _moments_rig(chk)
    print("group_facts: ALL PASS" if not fails else "group_facts: %d FAILED" % len(fails))
    return not fails


def _moments_rig(chk):
    """A GROUP'S NAMES CHANGE ONLY AT THE GROUP'S OWN MOMENTS - by hand over the first twelve trading days of 2024 (the cut's own slots), four
    names, a cadence of a week: one circle {A B C D} born at Jan 5's close (slot 3) and again at Jan 12's (slot 8). B leaves the set at slot 5
    and trades on; D has no candle at slots 5 and 6 and trades again at 7. A circle keeps B until it re-forms (placed, and counted in the
    others' average); a sector - a cut of the set - keeps the set's membership at the candle, so B has no group there from slot 5. THE MARKET
    STAYS: D, with no candle, is counted at no candle and holds no place; at slot 7 its whole change since slot 4 enters once."""
    import datetime as _dt
    import facts as _f
    import world as _W
    cal = XT.Calendar.xnys()
    t0 = int(_dt.datetime(2024, 1, 2, tzinfo=_dt.timezone.utc).timestamp()) * 1_000_000_000
    day = "1D"                                                                # the hand world's one size (world.hand)
    sl = XT.slots(cal, t0, t0 + 24 * 86400 * 1_000_000_000, day, _c.SESSION)[:12]
    st_, en_ = np.array([x[0] for x in sl], dtype=np.int64), np.array([x[1] for x in sl], dtype=np.int64)
    C = np.array([[10.0 + j for j in range(12)], [30.0 - j for j in range(12)], [11.0 + 2 * j for j in range(12)], [5.0 + j for j in range(12)]])
    C[3, 5:7] = np.nan
    member = np.ones(C.shape, dtype=bool)
    member[1, 5:] = False
    F_ = {"o": C, "c": C, "v": np.where(np.isnan(C), np.nan, 1e6), "vw": C.copy()}
    ids = ["A", "B", "C", "D"]
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    _g.MATRIX = _f.MATRIX = _W.hand(ids, st_, en_, F_, member)
    _g.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({t: "r.0" for t in ids})
    _g.SECTORS = {t: "S" for t in ids}
    gc = {"g": "cluster", "set": "sp500", "window": 2, "res": day, "cadence": "1W"}
    gs = {"g": "sector", "set": "sp500"}
    size = gc["res"]
    try:
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
        Gc, Gs = _g.table(gc, size), _g.table(gs, size)
        Rc, Pc = table("rank" + _g.tag(gc) + "(dollars)", size)["vals"], table("placed" + _g.tag(gc) + "(close)", size)["vals"]
        Rs, Ps = table("rank" + _g.tag(gs) + "(dollars)", size)["vals"], table("placed" + _g.tag(gs) + "(close)", size)["vals"]
        circle_keeps = _g.members_at(Gc, "A", 6) == ["A", "B", "C", "D"] and _g.members_at(Gc, "B", 6) == ["A", "B", "C", "D"] and _g.members_at(Gc, "A", 8) == ["A", "C", "D"] and _g.members_at(Gc, "B", 8) == []
        # slot 6: A 16, B 24, C 23, D none -> B 1st, C 2nd, A 3rd, three placed; in the sector B has no group there -> C 1st, A 2nd, two placed
        chk("A CIRCLE KEEPS ITS NAMES FROM BIRTH UNTIL IT RE-FORMS: B, out of the set from slot 5 and trading on, is held and placed at slot 6 (B 1st, C 2nd, A 3rd, three placed - D has no candle), and in no circle after the re-forming at slot 8",
            circle_keeps and Rc[1, 6] == 1 and Rc[2, 6] == 2 and Rc[0, 6] == 3 and np.isnan(Rc[3, 6]) and Pc[0, 6] == 3 and np.isnan(Rc[1, 8]), (Rc[:, 6].tolist(), Pc[:, 6].tolist(), _g.members_at(Gc, "A", 8)))
        chk("THE LIMIT: a sector - a cut of the set - keeps the set's membership at the candle: B has no group from slot 5, so at slot 6 C 1st, A 2nd, two placed",
            _g.members_at(Gs, "A", 6) == ["A", "C", "D"] and _g.members_at(Gs, "B", 6) == [] and np.isnan(Rs[1, 6]) and Rs[2, 6] == 1 and Rs[0, 6] == 2 and Ps[0, 6] == 2, (Rs[:, 6].tolist(), Ps[:, 6].tolist()))
        OG = table("othersgeo" + _g.tag(gc), size)["vals"]
        s6 = np.exp(np.mean([np.log(24 / 25), np.log(23 / 21)]))
        s7 = np.exp(np.mean([np.log(23 / 24), np.log(25 / 23), np.log(12 / 9)]))
        chk("THE MARKET STAYS: A's others at slot 6 count B (out of the set, held, trading) and C, never D (no candle); at slot 7 D's whole change since slot 4 enters once",
            abs(OG[0, 6] / OG[0, 5] - s6) < 1e-12 and abs(OG[0, 7] / OG[0, 6] - s7) < 1e-12, (OG[0, 5:8].tolist(), s6, s7))
    finally:
        _g.MATRIX = _f.MATRIX = None; _g.TREE = None; _g.SECTORS = None
        dq._load = load_was
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()


def _scale_rig(chk):
    """A PRICE OVER ANOTHER LINE IS STILL A PRICE LEVEL - by construction: one circle of three names priced 10, 100 and 1000, moving +1 %,
    -1 % and 0 % a candle. Each one's close over the others of its group is the price order at every candle, whatever they do (the reason a
    rank by it is refused, shown); a place by its return over 1 candle is the order of the moves: A first, C second, B last."""
    import facts as _f
    import world as _W
    k = 8
    C = np.array([[10.0 * 1.01 ** j for j in range(k)], [100.0 * 0.99 ** j for j in range(k)], [1000.0] * k])
    ids = ["A", "B", "C"]
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(k, dtype=np.int64) * S, np.arange(k, dtype=np.int64) * S + S
    F_ = {"o": C, "c": C, "v": np.full(C.shape, 1e6), "vw": C.copy()}
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    g = {"g": "cluster", "set": "sp500", "window": 2, "res": "1D"}
    T = _g.tag(g)
    import rules as _rl
    try:
        _g.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({t: "r.0" for t in ids})
        _g.MATRIX = _f.MATRIX = _W.hand(ids, st_, en_, F_, np.ones(C.shape, dtype=bool))
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
        OG = table("othersgeo" + T, g["res"])["vals"]
        ratio = C / OG
        valued = [j for j in range(k) if not np.isnan(ratio[:, j]).any()]
        by_price = all(place_among(ratio[:, j])[0].tolist() == [3, 2, 1] for j in valued)
        word = _rl.rank_refusal("close~/~othersgeo" + T)
        R = table("rank" + T + "(ret:1(close~/~othersgeo" + T + "))", g["res"])["vals"]
        ranked = [j for j in range(k) if not np.isnan(R[:, j]).any()]
        by_move = all(R[:, j].tolist() == [1, 3, 2] for j in ranked)
        chk("A PRICE OVER ANOTHER LINE IS STILL A PRICE LEVEL, by construction - names at 10, 100, 1000 moving +1 %, -1 %, 0 % a candle: their close over the others is the price order (1000, 100, 10) at every candle, so a place by it is refused in the owner's words; a place by its return over 1 candle is the order of the moves (A, C, B)",
            len(valued) >= 5 and by_price and word is not None and _refused(lambda: split("rank" + T + "(close~/~othersgeo" + T + ")"), word) and len(ranked) >= 4 and by_move,
            (ratio.tolist(), R.tolist(), word))
        brk = np.full(C.shape, np.nan)                                       # BROKEN ON PURPOSE: the place by the level itself, as the old word let it be read
        for j in valued:
            brk[:, j] = place_among(ratio[:, j])[0]
        chk("...RED with the place by the level itself: it never follows the moves", not any(brk[:, j].tolist() == [1, 3, 2] for j in valued), brk.tolist())
    finally:
        _g.MATRIX = _f.MATRIX = None; _g.TREE = None
        dq._load = load_was
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()


def _places_rig(chk):
    """A MEMBER'S PLACE AMONG ITS GROUP'S MEMBERS, BY ANY LINE - by hand on a matrix built in memory. Six names over six candles; one circle
    holds A B C D E through slot 2 and re-forms at slot 3's close to A B C D F (E leaves, F joins); B has no candle at slot 2; C and A tie
    at slot 2 and 3, C and D at slot 4. Every place by hand from the top and from the bottom (the count of those placed beside it); the leaver
    and the joiner at the re-forming close against the step over that candle; the line's past made with the world through slot 3 and again
    through slot 5; the group as it stands at the cursor (broken on purpose) red; a circle inside a circle; a place by a line that lives
    beyond the member's own candles (its close over the others of its group, an SMA of that, its close over another security's)."""
    import facts as _f
    import world as _W
    import indicators as I
    C = np.array([[10, 11, 12, 13, 14, 15], [20, 20, np.nan, 21, 22, 23], [30, 12, 12, 13, 9, 9], [5, 6, 7, 8, 9, 10], [15, 15, 15, 15, 15, 15], [1, 1, 1, 40, 40, 40]], dtype=float)
    ids = ["A", "B", "C", "D", "E", "F"]
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(6, dtype=np.int64) * S, np.arange(6, dtype=np.int64) * S + S
    F_ = {"o": C, "c": C, "v": np.where(np.isnan(C), np.nan, 1e6), "vw": C.copy()}
    member = np.ones(C.shape, dtype=bool)
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    tree = lambda end_ns, ids_: __import__("comove").hand_tree({t: "r.0" for t in "ABCDE"} if end_ns < int(en_[3]) else {t: "r.0" for t in "ABCDF"})
    g = {"g": "cluster", "set": "sp500", "window": 2, "res": "1D"}
    T = _g.tag(g)

    def world(k):
        """The world through slot k: the hand candles up to it."""
        _g.MATRIX = _f.MATRIX = _W.hand(ids, st_[:k + 1], en_[:k + 1], {f: v[:, :k + 1] for f, v in F_.items()}, member[:, :k + 1])
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()
    nan = float("nan")
    top = [[4, 4, 2, 3, 3, 3], [2, 1, nan, 2, 2, 2], [1, 3, 2, 3, 4, 5], [5, 5, 4, 5, 4, 4], [3, 2, 1, nan, nan, nan], [nan, nan, nan, 1, 1, 1]]
    placed = [[5, 5, 4, 5, 5, 5]] * 4 + [[5, 5, 4, nan, nan, nan], [nan, nan, nan, 5, 5, 5]]
    bottom = [[2, 2, 2, 2, 3, 3], [4, 5, nan, 4, 4, 4], [5, 3, 2, 2, 1, 1], [1, 1, 1, 1, 1, 2], [3, 4, 4, nan, nan, nan], [nan, nan, nan, 5, 5, 5]]   # 1 + the members whose value is smaller
    held = np.array([[True] * 6] * 4 + [[True] * 3 + [False] * 3, [False] * 3 + [True] * 3])   # E held through slot 2, F from slot 3

    def from_bottom(place=None):
        """Every member's place from the bottom at every slot, among the members its circle holds there (the owner's, or a stand-in's)."""
        f = place or (lambda v: globals()["place_among"](v, end="bottom")[0])
        return np.stack([f(np.where(held[:, j], C[:, j], np.nan)) for j in range(C.shape[1])], axis=1)
    same = lambda X, W_: np.array_equal(np.asarray(X, dtype=float), np.asarray(W_, dtype=float), equal_nan=True)
    try:
        _g.TREE = tree
        world(5)
        R = table("rank" + T + "(dollars)", g["res"])["vals"]
        P = table("placed" + T + "(close)", g["res"])["vals"]
        chk("A PLACE BY HAND: 1 + the members whose value is larger, equals the better place (A and C 2nd at slot 2, A and C 3rd at slot 3, C and D 4th at slot 4); B with no candle at slot 2 has no place and is not counted (4 placed); E holds no place after it left, F one from the close it joined",
            same(R, top), R.tolist())
        chk("THE COUNT OF THOSE PLACED IS A LINE BESIDE IT: by hand", same(P, placed), P.tolist())
        chk("ONE LINE OF PLACES READ FROM EITHER END: from the bottom 1 + the members whose value is smaller, equals the better place at that end (A and C 2nd at slot 2 and 3, C and D 1st at slot 4), no value no place: by hand", same(from_bottom(), bottom), from_bottom().tolist())
        v4 = np.array([5.0, 3.0, 1.0, 1.0, np.nan])
        t4, b4 = place_among(v4)[0], place_among(v4, end="bottom")[0]
        chk("5, 3, 1, 1 and one with no value, by hand: from the top 1, 2, 3, 3; from the bottom 4, 3, 1, 1; the bottom 1 names both tied lasts; the one with no value has no place at either end",
            same(t4, [1, 2, 3, 3, nan]) and same(b4, [4, 3, 1, 1, nan]) and [k for k in range(5) if b4[k] <= 1] == [2, 3], (t4.tolist(), b4.tolist()))
        old = lambda v: (lambda at, cnt: cnt + 1 - at)(*place_among(v))  # THE WRONG SENTENCE, broken on purpose: from the bottom = placed + 1 - the place
        chk("...RED with the bottom as placed + 1 - the place: the hand table (ties at the bottom end), and 5, 3, 1, 1's bottom 1 names neither tied last",
            not same(from_bottom(old), bottom) and [k for k in range(5) if old(v4)[k] <= 1] == [], (from_bottom(old).tolist(), old(v4).tolist()))
        turned = lambda v: place_among(v)[0]                            # broken on purpose: the order not turned at the bottom
        chk("...RED with the order not turned (the bottom read as the top)", not same(from_bottom(turned), bottom))
        ats_ = [int(e_) // 1_000_000 for e_ in en_]
        rb_r, rb_o = read_by("rank" + T + "(dollars)", g["res"], "A", ats_), read_by("othersgeo" + T, g["res"], "A", ats_)
        chk("A LINE AGAINST ITS GROUP SAYS THE GROUP IT READ, by hand: A's place read the circle chosen at each close - A B C D E through slot 2, A B C D F from slot 3; the others' average read the circle "
            "chosen when each candle began, less A - none at the first, B C D E over slots 1 to 3, B C D F from slot 4; the bases a line reads, at any depth",
            rb_r == [{"i": 0, "n": 5, "ids": list("ABCDE")}, {"i": 3, "n": 5, "ids": list("ABCDF")}] and rb_o == [{"i": 0, "n": 0, "ids": []}, {"i": 1, "n": 4, "ids": list("BCDE")}, {"i": 4, "n": 4, "ids": list("BCDF")}]
            and bases_in("sma:20(close~/~othersgeo" + T + ")") == ["othersgeo" + T] and bases_in("rank" + T + "(dollars)~/~othersgeo" + T) == ["rank" + T + "(dollars)", "othersgeo" + T] and bases_in("sma:20(close)") == [],
            (rb_r, rb_o))

        def door_ends(cols):
            """THE DOOR READS A PLACE BY ITS END: every name's series asked from the top is the hand's top row, from the bottom the hand's bottom row (its valued slots)."""
            got = {}
            for i_, nm in enumerate(ids):
                want = {"top": np.asarray(top[i_], dtype=float), "bottom": np.asarray(bottom[i_], dtype=float)}
                for end_ in ENDS:
                    c_ = cols("rank" + T + "(dollars)", g["res"], nm, None, None, _c.SESSION, end_)["c"]
                    got[(nm, end_)] = np.asarray(c_, dtype=float).tolist()
                    if not same(c_, want[end_][~np.isnan(want[end_])]):
                        return False, got
            return True, got
        ok_, got_ = door_ends(columns)
        chk("THE DOOR READS A PLACE BY ITS END: each name's series asked from the bottom is its bottom row by hand, from the top its top row (a rule's 'is within / enters / leaves the bottom' reads the first)", ok_, got_)
        top_door = lambda spec, size, name, t0, t1, parts, end_: columns(spec, size, name, t0, t1, parts, "top")   # broken on purpose: the door reads the top table for a bottom ask
        chk("...RED with the door reading the top table for a bottom ask", not door_ends(top_door)[0])
        # THE OWNER'S WORD, EACH BREAK RED: the one definition replaced by a wrong one, the hand table above must turn red - ties counted apart,
        # a member with no value counted (last), the count counting the unplaced
        owner = globals()["place_among"]

        def by_group(one):
            """A break of one group's places, made for every group of a candle (the owner's own shape)."""
            def f(v, groups=None, end="top"):
                v = np.asarray(v, dtype=np.float64)
                lab = np.zeros(len(v), dtype=np.int64) if groups is None else np.asarray(groups, dtype=np.int64)
                out, cnt = np.full(v.shape, np.nan), np.zeros(len(v), dtype=np.int64)
                for k in np.unique(lab):
                    sel = lab == k
                    out[sel], cnt[sel] = one(v[sel])
                return out, cnt
            return f

        def broken_tie(v):
            out, have = np.full(v.shape, np.nan), ~np.isnan(v)
            out[np.flatnonzero(have)[np.argsort(-v[have], kind="stable")]] = np.arange(1, int(have.sum()) + 1)
            return out, int(have.sum())

        def broken_novalue(v):
            at, _c_ = owner(np.where(np.isnan(v), -np.inf, v))
            return at, int((~np.isnan(at)).sum())

        def broken_count(v):
            return owner(v)[0], len(v)
        red = {}
        for word, brk in (("ties counted apart", broken_tie), ("a member with no value counted", broken_novalue), ("the count counting the unplaced", broken_count)):
            globals()["place_among"] = by_group(brk)
            try:
                _TABLES.clear()
                Rb, Pb = table("rank" + T + "(dollars)", g["res"])["vals"], table("placed" + T + "(close)", g["res"])["vals"]
                red[word] = not (same(Rb, top) and same(Pb, placed))
            finally:
                globals()["place_among"] = owner
        _TABLES.clear()
        chk("...EACH BREAK OF THE OWNER'S WORD IS RED against the hand table: %s" % ", ".join("%s %s" % (k, "red" if v else "NOT red") for k, v in red.items()), len(red) == 3 and all(red.values()), red)
        OG = table("othersgeo" + T, g["res"])["vals"]
        step3 = np.exp(np.mean([np.log(21 / 20), np.log(13 / 12), np.log(8 / 7), np.log(15 / 15)]))
        chk("BOTH HALVES AT THE RE-FORMING CLOSE: the place at slot 3 is among the group chosen at that close (E none, F 1st), while A's step over that candle is over the members when it began (B C D E, never F's x40)",
            np.isnan(R[4, 3]) and R[5, 3] == 1 and abs(OG[0, 3] / OG[0, 2] - step3) < 1e-12, (OG[0, 3] / OG[0, 2], step3))
        cursor = np.full(C.shape, np.nan)                                     # BROKEN ON PURPOSE: every candle ranked among the group as it stands at the cursor (slot 5)
        G = _g.table(g, g["res"])
        last = _g.held_at(G, 5)[0]
        for j in range(6):
            at, _n = place_among(np.where(np.isin(np.arange(6), last), C[:, j], np.nan)[last])
            cursor[last, j] = at
        chk("...the group as it stands at the cursor, read back (broken on purpose): red against the hand places (E unplaced at slot 0, F placed there)", not same(cursor, top), cursor.tolist())
        world(3)
        R3, P3 = table("rank" + T + "(dollars)", g["res"])["vals"], table("placed" + T + "(close)", g["res"])["vals"]
        world(5)
        R5, P5 = table("rank" + T + "(dollars)", g["res"])["vals"], table("placed" + T + "(close)", g["res"])["vals"]
        chk("A LINE'S PAST NEVER MOVES: the places and the counts made with the world through slot 3 and again through slot 5, equal through slot 3", same(R3, R5[:, :4]) and same(P3, P5[:, :4]), (R3.tolist(), R5.tolist()))
        Gq = _g.table(g, g["res"])
        ratio = np.where(~np.isnan(C) & ~np.isnan(OG), C / OG, np.nan)
        over_e = np.where(~np.isnan(C) & ~np.isnan(C[4]), C / C[4], np.nan)

        def stepped(V, f):
            """f(previous, this) over each member's candles where the line has a value (the engine's step passes the others over)."""
            out = np.full(V.shape, np.nan)
            for i in range(V.shape[0]):
                cols = [j for j in range(V.shape[1]) if not np.isnan(V[i, j])]
                for x, j in enumerate(cols[1:], start=1):
                    out[i, j] = f(V[i, cols[x - 1]], V[i, j])
            return out

        def placed_by_hand(V):
            out = np.full(V.shape, np.nan)
            for j in range(V.shape[1]):
                for rows in _g.held_at(Gq, j):
                    out[rows, j] = place_among(V[rows, j])[0]
            return out
        sma = stepped(ratio, lambda a_, b_: (a_ + b_) / 2)
        Q = table("rank" + T + "(ret:1(close~/~othersgeo" + T + "))", g["res"])["vals"]
        Q2 = table("rank" + T + "((close~/~othersgeo" + T + ")~%~sma:2(close~/~othersgeo" + T + "))", g["res"])["vals"]
        Qs = table("rank" + T + "(ret:1(close~/~close~sE))", g["res"])["vals"]
        hand_q, hand_q2 = placed_by_hand(stepped(ratio, lambda a_, b_: b_ / a_ - 1)), placed_by_hand(np.where(np.isnan(sma), np.nan, ratio / sma - 1))
        hand_qs = placed_by_hand(stepped(over_e, lambda a_, b_: b_ / a_ - 1))
        chk("ANY LINE A MEMBER CAN READ, ONE WITH NO SCALE: the return over 1 candle of its close over the others of its group, its distance to its own SMA 2 (stepped over the candles where both sides have one), the return of its close over another security's - each place the place of the values by hand",
            same(Q, hand_q) and same(Q2, hand_q2) and same(Qs, hand_qs) and not np.isnan(Q2[0, 2]) and split("rank" + T + "(ret:1(close~/~close~sE))")[2] == "ret:1(close~/~close~sE)",
            (Q.tolist(), hand_q.tolist(), Q2.tolist(), hand_q2.tolist(), Qs.tolist(), hand_qs.tolist()))
        import rules as _rl
        level_ = {L_: _rl.rank_refusal(L_) for L_ in ("close", "close~/~othersgeo" + T, "sma:2(close~/~othersgeo" + T + ")", "close~/~close~sE")}
        chk("A RANK READS WHAT HAS NO SCALE, REFUSED WHERE THE PLACE IS MADE in the one owner's words: a place by the close, by its close over the others of its group, by an SMA 2 of that, by its close over another security's",
            all(w_ and _refused(lambda L_=L_: split("rank" + T + "(" + L_ + ")"), w_) for L_, w_ in level_.items()) and "share price" in level_["close~/~othersgeo" + T], level_)
        chk("REFUSED IN WORDS: a lifelong cluster's place is a cluster's, never a member's; a part with a size of its own",
            _refused(lambda: split("rank" + T + "(rank~l(ret:1))"), "a member has none") and _refused(lambda: split("placed" + T + "(close~/~othersgeo" + T + "~s/1W)")))
        nan_ = float("nan")
        ex_ = [extreme_among(v_, e_) for v_, e_ in (([3.0, 7.0, 7.0], "top"), ([3.0, 7.0, 7.0], "bottom"), ([nan_, 2.0, nan_, -4.0], "top"), ([nan_, 2.0, nan_, -4.0], "bottom"), ([-5.0, -1.0], "top"), ([0.0, nan_], "bottom"))]
        chk("THE HIGHEST AND THE LOWEST AMONG THE MEMBERS, BY HAND: a tie is the one value; a member with no value is not counted (not read as 0: the highest of -5 and -1 is -1, the lowest of 0 and none is 0); none with a value is unknown, at either end; an end that is neither is refused",
            ex_[:2] == [7.0, 3.0] and ex_[2:] == [2.0, -4.0, -1.0, 0.0] and np.isnan(extreme_among([nan_, nan_], "top")) and np.isnan(extreme_among([], "bottom")) and _refused(lambda: extreme_among([1.0], "middle")), ex_)
        _g.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({"A": "r.0", "B": "r.0", "C": "r.0.0", "D": "r.0.0"})
        world(5)
        N = table("rank" + T + "(dollars)", g["res"])["vals"]
        NP = table("placed" + T + "(close)", g["res"])["vals"]
        chk("A CIRCLE INSIDE A CIRCLE: A's group (r.0) holds A B and the circle inside it (C D) - at slot 0 A 3rd of 4; C's group is the inner circle - C 1st, D 2nd of 2",
            N[0, 0] == 3 and N[1, 0] == 2 and N[2, 0] == 1 and N[3, 0] == 2 and NP[0, 0] == 4 and NP[2, 0] == 2 and np.isnan(N[4, 0]), (N[:, 0].tolist(), NP[:, 0].tolist()))
    finally:
        _g.MATRIX = _f.MATRIX = None; _g.TREE = None
        dq._load = load_was
        _TABLES.clear(); _g._TABLES.clear(); _f._TABLES.clear()


def _refused(fn, text=None):
    try:
        fn()
        return False
    except ValueError as ex:
        return text is None or text in str(ex)


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
