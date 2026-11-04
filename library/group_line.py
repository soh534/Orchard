"""THE LINE OF A GROUP (the world program's step 4b, 2026-10-13): a ranked basket, a co-move cluster or a sector - a recipe
(library/selection.py) - drawn, read by indicators and traded as ONE closes-only series, built from the world matrix by one rule at
every candle size.

  THE PATH. The group was chosen from candles of its recipe's size (`res`) ended by its moment; THE CIRCLE IS BORN AT ITS CLOSE
  (2026-10-28): the candle holding that moment, or ending at it - the last one begun before it - is its birth candle, and its
  line is 100 at that candle's end (a day's candle runs to midnight under the cut while its session closes at 16:00: the day the cursor
  stands on is known at its close and is the birth, never the day before). Its line is REBALANCED AT EACH CANDLE
  OF THAT SIZE: at every candle's end the level is the previous end's level times the mean of the members' close / previous close over
  the members priced at both (fewer than two: no value; the next candle compounds from the level held), the whole path scaled so the
  birth candle's end reads 100 (the line carries its whole past: prices before the basket existed are not
  forward-looking, only trading there would be). THE AVERAGING (`avg`, 2026-11-02: one of AVGS, travelling with the group
  wherever its line is read): 'rebal' the rebalanced line above; 'members' rebalanced when its members change - equal weights set at each
  re-forming, held between (a group chosen at a moment has its birth for its only re-forming: bought and held); 'hold' BOUGHT AND HELD
  (`hold`): one unit of every member priced at the birth, each worth 100
  there; from the next candle on, 100 times the mean of each member's last price / its birth close (a member that stops trading keeps
  its last close); before and at the birth, the rebalanced past scaled to 100 at the birth. The purchase - the open of the first candle
  of the recipe's size beginning at or after the moment - is the first TRADE in the instrument, the engine's and the book's, never the line's origin: a circle chosen at
  the latest close has its line and its members' lines before any open has traded, and nothing moves when it does.

  INSIDE A CANDLE OF THE RECIPE'S SIZE (a chart or a strategy at a finer size): the value at a moment is the level at the last candle of
  the recipe's size ended by then, times the mean of each member's last price inside the candle under way / its close at that last
  end, over the members that have traded in the candle under way by then (fewer than two: no value) - so a finer candle ending where a
  candle of the recipe's size ends reads exactly its level; held: 100 times the mean of last price / purchase open. At a coarser size
  the value at a candle's end is the path's value there. No code here reads a size: the recipe names one, the chart names one, and the
  same arithmetic runs over whichever candles those are.

  THE DATA: the members' own candles from the world matrix (world.matrix over the named ids: each security's own cells, member of any
  index or not; a stretch reaching the clock is the matrix's own business - the settled stretch kept, the slot under way built from the
  feed's tail), so the candle under way is the line's too.

  columns(recipe, avg, size, t0, t1, parts) -> {start, end, c (closes alone)}     candles(...) -> the one candle dict (candles.dicts)
  records(recipe, avg) -> the engine's records of the line (candles.LineRecord at the recipe's size and at the finest size)

Run: python group_line.py (rigs on matrices built in memory)."""
import sys
from memo import Memo

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import selection as sel
import world as _world


def _ffill_index(C):
    """For each cell, the index (along the slots) of the last slot at or before it where the member had a close; -1 before its first."""
    n, m = C.shape
    idx = np.where(~np.isnan(C), np.arange(m)[None, :], -1)
    return np.maximum.accumulate(idx, axis=1) if m else idx


def _cells(ds, ids, size, a, b, parts):
    """The members' own candles of `size` over [a, b) as (starts, ends, opens n x m, closes n x m, the ids found) - the world matrix over
    the named ids in the world `ds` (a stretch reaching past the kept cube's end is the matrix's own business: the settled stretch kept,
    the tail built)."""
    M = _world.matrix(ds, "full", dq.FLOOR, size, int(a), int(b), parts, ids=list(ids))
    if not M.m:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros((0, 0)), np.zeros((0, 0)), []
    return np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64), M.vals("o", 0, M.m), M.vals("c", 0, M.m), list(M.ids)


def _mean_ratio(num, den, ok):
    """The mean of num / den over the members where `ok`, per slot; NaN where fewer than two."""
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(ok, num / np.where(ok, den, 1.0), 0.0)
    cnt = ok.sum(axis=0)
    return np.where(cnt >= 2, r.sum(axis=0) / np.maximum(cnt, 1), np.nan)


AVGS = ("rebal", "members", "hold")                    # A GROUP'S AVERAGING (2026-11-02): rebalanced each candle, rebalanced when its members change, bought and held


def check_avg(avg):
    """A group's averaging, refused by name when it is none of the three."""
    if avg not in AVGS:
        raise ValueError("a group's line is rebalanced each candle (rebal), rebalanced when its members change (members) or bought and held (hold), not %r" % (avg,))
    return avg


class Path:
    """THE LINE AT ITS RECIPE'S SIZE over the whole history to the moment b: the candles' starts and ends, the members' opens and closes
    (n x m), the level at each candle's end (`L`, NaN where none), and what the inside rule needs - the rebalanced levels before scaling
    (`eq`), the scale (`scale`), the purchase slot (`p`, None when none has begun by b), the members bought and their purchase opens
    (`base`, NaN for a member not bought) and `hold`."""

    def __init__(self, recipe, avg, b, parts):
        r = sel.check(recipe)
        self.ids = sel.members(r)
        self.avg = check_avg(avg)
        self.hold = self.avg in ("hold", "members")                   # a group chosen at a moment: its birth is its only re-forming - rebalanced when its members change is bought and held
        self.born_at = sel.born(r)
        ds = dq._load()                                               # the line's candles in the world as it stands (today's units; the members were chosen as of the recipe's moment)
        mx = ds["matrix"]
        self.starts, self.ends, self.O, self.C, self.names = _cells(ds, self.ids, r["res"], int(mx["starts"][0]), b, parts)
        C = self.C
        n, m = C.shape
        prev, cur = C[:, :-1], C[:, 1:]
        ok = (prev > 0) & (cur > 0)
        mean = _mean_ratio(cur, prev, ok)                             # the step from each candle's end to the next
        valid = ~np.isnan(mean)
        eq = np.full(m, np.nan)
        if valid.any():
            g = np.cumprod(np.where(valid, np.nan_to_num(mean, nan=1.0), 1.0))   # the mean of close / previous close is the step's factor
            eq[1:] = np.where(valid, 100.0 * g, np.nan)
            eq[int(np.argmax(valid))] = 100.0                         # the compounding's own base: the end before the first step with two members priced
        self.eq = eq
        self.last = np.where(_ffill_index(C) >= 0, np.take_along_axis(C, np.maximum(_ffill_index(C), 0), axis=1), np.nan)   # each member's last close by each candle's end (NaN before its first)
        b0 = int(np.searchsorted(self.starts, self.born_at, side="left")) - 1   # THE BIRTH: the candle of the recipe's size holding the moment the group was chosen, or ending at it - the last one begun before it (a day's candle runs to midnight under the cut while its session closes at 16:00, and the moment is the session's close: the day the cursor stands on, known at its close, not the day before)
        self.b0 = b0 if 0 <= b0 < m else None
        self.base = np.full(n, np.nan)                                # held: each member's birth close (NaN: not priced at the birth - the line never takes it on)
        self.scale = float("nan")                                     # the rebalanced path's scale: 100 at the birth
        L = np.full(m, np.nan)
        if self.b0 is not None:
            if eq[b0] == eq[b0] and eq[b0] > 0:
                self.scale = 100.0 / eq[b0]
                L = eq * self.scale
            if self.hold:
                priced = C[:, b0] > 0
                if priced.sum() >= 2:
                    self.base = np.where(priced, C[:, b0], np.nan)
                    last = C[:, b0:]
                    idx = _ffill_index(last)
                    px = np.take_along_axis(last, np.maximum(idx, 0), axis=1)
                    okh = (idx >= 0) & priced[:, None]
                    held = _mean_ratio(px, self.base[:, None], okh) * 100.0   # 100 at the birth by construction; from the next candle on, the units' mean
                    L = np.concatenate([L[:b0], held])
        self.L = L
        # met at the birth): 100 x its close / its birth close - a point wherever it has a candle, before the birth and after; every member
        # priced at the birth is 100 there, where the line is 100, so the lines meet at the birth, and held, the line is their mean from
        # the next candle on. mbase: the birth close; mref: the line's value there (100); NaN for a member not priced at the birth.
        self.mbase = np.full(n, np.nan)
        self.mref = np.full(n, np.nan)
        if self.b0 is not None:
            priced = C[:, b0] > 0
            self.mbase = np.where(priced, C[:, b0], np.nan)
            self.mref = np.where(priced, 100.0, np.nan)

    def periods(self):
        """THE MEMBERS OVER TIME: [(the moment they take effect, their names)] - a group chosen at a moment holds its names from its birth."""
        return [(int(self.born_at), list(self.names))]

    def held(self, q):
        """Is candle q of the recipe's size inside a held stretch - its value the members' last prices against a base close, not a
        rebalanced step (the inside rule reads it so)."""
        return self.hold and self.b0 is not None and q > self.b0

    def members_at(self, starts, ends):
        """THE MEMBERS IN FORCE AT EACH CANDLE of `starts` / `ends` (epoch ns): (names, names x candles) - a group chosen at a moment holds
        its names at every candle (the basket is those names, its past and after)."""
        return list(self.names), np.ones((len(self.names), len(starts)), dtype=bool)

    @property
    def nbytes(self):
        """What the path holds in memory: its arrays and its names."""
        return sum(int(x.nbytes) for x in vars(self).values() if isinstance(x, np.ndarray)) + sys.getsizeof(self.ids) + sys.getsizeof(self.names)

    def inside(self, q, px, traded):
        """The value inside candle q of the recipe's size: `px` each member's last price (n x k), `traded` whether it counts (n x k)."""
        if self.hold and self.b0 is not None and q > self.b0:
            okh = traded & ~np.isnan(self.base)[:, None]
            return _mean_ratio(px, self.base[:, None], okh) * 100.0
        if q < 1 or self.eq[q - 1] != self.eq[q - 1] or self.scale != self.scale:
            return np.full(px.shape[1], np.nan)
        ref = self.C[:, q - 1]
        okr = traded & (ref > 0)[:, None]
        return self.eq[q - 1] * self.scale * _mean_ratio(px, ref[:, None], okr)


PATHS_BUDGET = 512 * 1024 ** 2                                   # bytes of the lines' paths kept in memory
_PATHS = Memo(budget=PATHS_BUDGET, weigh=lambda P: P.nbytes)     # (recipe, avg, parts, the moment reached, the dataset) -> its Path (memo.py: the request threads share it; bounded by its bytes alone - a count evicted a stack's own lines)
_FIRSTS = Memo(256)                                              # (recipe, avg, size, parts, the dataset) -> the line's first candle of that size (first_moment)
_MISS = object()


def path(recipe, avg, b, parts):
    key = (sel.encode(recipe), check_avg(avg), tuple(parts), int(b), dq._load_full()["mtime"], tuple(_c.known_by(b)))   # KEPT BY WHAT IT READ (2026-11-02): the slot under way's candles are the market reply's - its stamp names them
    hit = _PATHS.get(key)
    if hit is not None:
        return hit
    if sel.check(recipe)["kind"] == "lineage":                         # THE LINEAGE'S PATH (2026-10-30, library/lineage.py): the same shape, the members of each period
        import lineage as _ln
        P = _ln.LineagePath(recipe, avg, b, parts)
    else:
        P = Path(recipe, avg, b, parts)
    return _PATHS.put(key, P)


def columns(recipe, avg, size, t0=None, t1=None, parts=_c.SESSION):
    """THE LINE'S CANDLES OF `size` OVER [t0, t1) (nanoseconds; None open) as columns {start, end, c} - closes alone (o h l v vw NaN, n 0):
    at each candle's end the path's level when no candle of the recipe's size is under way there, else the inside rule over the members'
    candles of `size` since that candle began."""
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = lambda size_: XT.reach(cal, now, size_)                   # the moment the data reaches (exchange_time.reach, 2026-10-31): the slot under way, filled so far; nothing under way, the last slot's end
    P = path(recipe, avg, reach(sel.check(recipe)["res"]), parts)
    b = reach(size) if t1 is None else min(int(t1), reach(size))
    starts_r, ends_r = P.starts, P.ends
    m_r = len(starts_r)
    none = np.zeros(0, dtype=np.int64)
    if not m_r or b <= int(starts_r[0]):
        return _closes_only(none, none, np.zeros(0))
    lo = int(starts_r[0]) if t0 is None else max(int(t0), int(starts_r[0]))
    if lo >= b:
        return _closes_only(none, none, np.zeros(0))
    q0 = int(np.searchsorted(ends_r, lo, side="right"))              # the first candle of the recipe's size not ended by lo
    a = min(lo, int(starts_r[q0])) if q0 < m_r else lo                # the members' candles since the candle under way at lo began
    s0 = XT.span(cal, lo, size)
    if s0 is not None:
        a = min(a, int(s0[0]))                                        # and from the start of the candle of `size` holding lo (a coarser one may begin before it)
    starts, ends, O, C, names = _cells(dq._load(), P.ids, size, a, b, parts)
    if not len(starts):
        return _closes_only(none, none, np.zeros(0))
    show = starts < (b if t1 is None else int(t1))                      # the candles begun in the window asked - the one rule (2026-10-14): the candle holding its end as it stands there (an open start: every candle from the line's first)
    if t0 is not None:
        show &= starts >= int(t0)
    jj = np.searchsorted(ends_r, ends, side="right") - 1              # the last candle of the recipe's size ended by each candle's end
    q = jj + 1
    under = (q < m_r) & (q >= 0)
    under &= np.where(under, starts_r[np.minimum(q, m_r - 1)] < ends, False)
    vals = np.where(jj >= 0, P.L[np.maximum(jj, 0)], np.nan)
    if under.any():
        idx = _ffill_index(C)
        px = np.take_along_axis(C, np.maximum(idx, 0), axis=1)
        qs = np.minimum(np.maximum(q, 0), m_r - 1)
        began = starts_r[qs][None, :]
        traded = (idx >= 0) & (ends[np.maximum(idx, 0)] > began)      # the member has a candle ending inside the candle under way, by this one's end
        inside = np.full(len(starts), np.nan)
        for qq in np.unique(q[under]):
            sel_ = under & (q == qq)
            if P.held(int(qq)):                                       # a held stretch: the members' last prices against its base close
                before = P.last[:, qq - 1][:, None] if qq >= 1 else np.full((C.shape[0], 1), np.nan)
                last = np.where(idx >= 0, px, before)                 # held: a member's last price by then - its candle inside the one under way, else its last close before it
                inside[sel_] = P.inside(int(qq), last[:, sel_], ~np.isnan(last[:, sel_]))
            else:
                inside[sel_] = P.inside(int(qq), px[:, sel_], traded[:, sel_])
        vals = np.where(under, inside, vals)
    opens = _line_opens(P, starts, ends, O, C)
    keep = show & ~np.isnan(vals)
    lev = np.zeros((0, len(starts)))
    if C.shape[0] == len(P.mbase):
        with np.errstate(invalid="ignore", divide="ignore"):
            lev = np.where(C > 0, P.mref[:, None] * C / P.mbase[:, None], np.nan)   # each member's own line in the line's units (Path.mbase / mref) at this size's closes: a point where it has a candle
    return _closes_only(starts[keep], ends[keep], vals[keep], lev[:, keep], names if lev.shape[0] == len(names) else [], opens[keep])


def _line_opens(P, starts, ends, O, C):
    """A GROUP'S OPEN IS ITS OWN LINE'S (2026-11-04: a group has its close and its open, no high or low), AT EVERY CANDLE: the rule its close follows, over each member's open at that candle, or its last
    close before it when it has no candle there. Rebalanced: the level before times the mean of open / close before, over the members priced at both, two or no value, as the close's step; held past the birth: 100
    times the mean over the bought members of that price / its birth close."""
    starts_r = P.starts
    m_r = len(starts_r)
    q = np.searchsorted(P.ends, starts, side="right")                 # the candle of the recipe's size under way as each begins
    out = np.full(len(starts), np.nan)
    idx = _ffill_index(C)
    before = np.concatenate([np.full((C.shape[0], 1), -1), idx[:, :-1]], axis=1)
    last = np.where(before >= 0, np.take_along_axis(C, np.maximum(before, 0), axis=1), np.nan)
    px = np.where(O > 0, O, last)
    traded = (O > 0) | ((before >= 0) & (ends[np.maximum(before, 0)] > starts_r[np.minimum(q, m_r - 1)][None, :]))
    for qq in np.unique(q[q < m_r]):
        sel_ = q == qq
        if P.held(int(qq)):
            held_at = P.last[:, qq - 1][:, None] if qq >= 1 else np.full((C.shape[0], 1), np.nan)
            held = np.where(np.isnan(px), held_at, px)
            out[sel_] = P.inside(int(qq), held[:, sel_], ~np.isnan(held[:, sel_]))
        else:
            out[sel_] = P.inside(int(qq), px[:, sel_], traded[:, sel_])
    return out


def _closes_only(starts, ends, c, m=None, ids=(), o=None):
    n = len(starts)
    nan = np.full(n, np.nan)
    return {"start": np.asarray(starts, dtype=np.int64), "end": np.asarray(ends, dtype=np.int64), "o": nan.copy() if o is None else np.asarray(o, dtype=np.float64), "h": nan.copy(), "l": nan.copy(),
            "c": np.asarray(c, dtype=np.float64), "v": nan.copy(), "vw": nan.copy(), "n": np.zeros(n),
            "m": np.zeros((0, n)) if m is None else np.asarray(m, dtype=np.float64), "ids": list(ids)}   # m: the members' own lines (members x candles) in the ids' order, NaN where a member has no candle


def take(vals, mask, how):
    """A LINE THE GROUP TAKES FROM ITS MEMBERS, per candle: `vals` members x candles (NaN: no value), `mask` the members in force; their
    sum ('sum', an amount) or their mean ('mean', a rate) over the members in force with a value - NaN where none has one."""
    ok = mask & ~np.isnan(vals)
    cnt = ok.sum(axis=0)
    tot = np.where(ok, vals, 0.0).sum(axis=0)
    if how == "sum":
        return np.where(cnt > 0, tot, np.nan)
    if how == "mean":
        return np.where(cnt > 0, tot / np.maximum(cnt, 1), np.nan)
    raise ValueError("a group takes a line from its members as their sum or their mean: %r" % how)


def read_id(recipe, parts=_c.SESSION):
    """THE IDENTITY OF WHAT A GROUP'S LINE READS: its set's cells and who was in it (world.set_id) at the candle size its recipe names, as far as they stand laid (world.laid_through); never the world's version."""
    r = sel.check(recipe)
    ds = dq._load()
    return _world.set_id(_world.matrix(ds, r["set"], dq.FLOOR, r["res"], int(ds["matrix"]["starts"][0]), _world.laid_through(ds, r["res"]), parts))


def membership(recipe, parts=_c.SESSION):
    """THE GROUP'S MEMBERS OVER TIME (2026-11-02, a strategy that trades the group holds them as its line does): (periods, ended) - [(the
    moment they take effect, their names)] and the moment a lifelong cluster ended (None: it lives) - the path's own."""
    r = sel.check(recipe)
    P = path(r, "rebal", XT.reach(XT.Calendar.xnys(), XT.now_ns(), r["res"]), parts)
    return P.periods(), getattr(P, "ended_at", None)


def of_members(recipe, spec, size, starts_ms, ends_ms, parts):
    """A LINE A GROUP TAKES FROM ITS MEMBERS (2026-11-02: amounts add up, rates average - rules.group_take) at the candles of
    `size` of `starts_ms` / `ends_ms`: each member's value of the line at each candle - the facts table over the recipe's set, the numbers
    the treemap reads - over the members in force when the candle began (the path's members_at), summed or averaged; None where no member
    has a value."""
    r = sel.check(recipe)
    P = path(r, "rebal", XT.reach(XT.Calendar.xnys(), XT.now_ns(), r["res"]), parts)   # the members in force: whatever the averaging
    st = np.asarray([int(t) * 1_000_000 for t in starts_ms], dtype=np.int64)
    names, mask = P.members_at(st, np.asarray([int(t) * 1_000_000 for t in ends_ms], dtype=np.int64))
    return taken(names, mask, st, spec, r["set"], size, parts)


def taken(names, mask, st, spec, set_name, size, parts):
    """The line over `names` x the candles beginning at `st` (nanoseconds), as a group takes it (rules.group_take) over the members `mask` holds in force: the facts table's numbers, the treemap's. The one reading of a group's line of whole candles: its chart's (of_members) and the engine's (lineage.member_line)."""
    import facts as _f
    import rules as _rl
    how = _rl.group_take(spec)
    T = _f.table(spec, set_name, size, parts, _f.MATRIX)
    vals = np.full((len(names), len(st)), np.nan)
    if len(T["starts"]) and len(st):
        idx = np.minimum(np.searchsorted(T["starts"], st), len(T["starts"]) - 1)
        hit = T["starts"][idx] == st                                   # the candles of the table's cut that are the chart's own
        for i, t in enumerate(names):
            row = T["row"].get(t)
            if row is not None:
                vals[i, hit] = T["vals"][row, idx[hit]]
    out = take(vals, mask, how)
    return [None if v != v else float(v) for v in out.tolist()]


def candles(recipe, avg, size, t0=None, t1=None, eth="0"):
    """The line's candles of `size` over [t0, t1) as the one candle dict (candles.dicts), the parts of the trading day the chart shows.
    THE MEMBERS' LINES ARE A LAYER (2026-10-30): a candle reply is candles; the members' lines are served by member_lines on the same
    arguments (the single chart's context, asked by it alone - a stack of eighty circles asks for the lines alone)."""
    parts, _pool = _c.parts_of_eth(eth)
    return _c.dicts(columns(recipe, avg, size, t0, t1, parts), parts)


def member_lines(recipe, avg, size, t0=None, t1=None, eth="0"):
    """THE MEMBERS' LINES (EACH MEMBER'S LINE BESIDE THE AVERAGE, 2026-10-27; a layer of its own 2026-10-30): each member's own line in the
    line's units at the candles of `size` over [t0, t1) - the same columns `candles` hands back for these arguments, so the arrays align
    with the candles by construction. {"members": the ids in the arrays' order, "m": [[the level or None per candle] per member]}."""
    parts, _pool = _c.parts_of_eth(eth)
    cols = columns(recipe, avg, size, t0, t1, parts)
    M = cols["m"]
    return {"members": list(cols["ids"]), "m": [[None if v != v else float(v) for v in M[j].tolist()] for j in range(M.shape[0])]}


def first_moment(recipe, avg, size, parts=_c.SESSION, rows=None, t0=None):
    """THE LINE'S FIRST CANDLE OF A SIZE (2026-10-29, a chart that would not scroll back past a circle's birth): the start (epoch ms)
    of the first candle of `size` with a level - the line's own first candle, by the one rule its candles are laid by (columns from the
    history's start), the same whatever stretch a chart shows. A line has its past before its birth, so its first candle is never the
    birth. Kept per recipe, averaging, size and parts for the world as it stands. None when the line has no candle of that size.
    WITHOUT A SECOND PASS (the same evening: a sector's reply computed its line twice): `rows` and `t0` are the caller's own reply and
    the start it asked from - a reply that began at or before the history's start already holds the first candle; otherwise the rule
    is run over a stretch from the history's start that doubles until a candle appears (cheap where the data begins early)."""
    key = (sel.encode(recipe), check_avg(avg), size, tuple(parts), dq._load_full()["mtime"])
    hit = _FIRSTS.get(key, _MISS)
    if hit is not _MISS:
        return hit
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    r = sel.check(recipe)
    P = path(r, avg, XT.reach(cal, now, r["res"]), parts)
    if rows is not None and len(P.starts) and (t0 is None or int(t0) <= int(P.starts[0])):
        out = int(rows[0]["t"]) if len(rows) else None
    else:
        out = None
        held = np.flatnonzero(~np.isnan(P.L))
        if len(held):
            a0, t1, end = int(P.starts[0]), int(P.ends[int(held[0])]) + 1, int(P.ends[-1])
            while True:
                cols = columns(recipe, avg, size, None, t1, parts)
                if len(cols["start"]):
                    out = int(cols["start"][0]) // 1_000_000
                    break
                if t1 >= end:
                    break
                t1 = min(end, a0 + 2 * (t1 - a0))
    return _FIRSTS.put(key, out)


def records(recipe, avg):
    """THE ENGINE'S RECORDS OF THE LINE: its candles at the recipe's size and at the finest size there is (the door builds every other
    size from them, as a security's), worked out for the trading days asked (candles.LineRecord); the files they read are the members'."""
    r = sel.check(recipe)
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    P = path(r, avg, XT.reach(cal, now, r["res"]), _c.SESSION)
    held = np.flatnonzero(~np.isnan(P.L))
    first_start = int(P.starts[held[0]]) if len(held) else None                                  # the first candle with a level
    first_inside = int(P.starts[held[0] + 1]) if len(held) and held[0] + 1 < len(P.starts) else None   # the first candle the inside rule can price: it reads the level before it

    def files():
        ds = dq._load()
        out = set()
        for t in P.ids:
            for rec in _c.store_records(t, ds, cal):
                out |= rec.files()
        return out
    make = lambda size: (lambda t0, t1: columns(r, avg, size, t0, t1, _c.SESSION))
    reads = lambda upto: _c._line_read(P.starts, P.ends, [P.L], upto)                            # the path's level: what its candles of every size are made from
    return [_c.LineRecord(r["res"], make(r["res"]), cal, first_start, files, reads=reads), _c.LineRecord(_c.FINEST, make(_c.FINEST), cal, first_inside, files, reads=reads)]


# ---------------------------------------------------------------- rigs ----------------------------------------------------------------
def _rig_matrix(names, size, a, b, parts, candles_of):
    """A matrix built in memory: the slots of `size` over [a, b) by the one cut, each member's (open, close) per slot from
    `candles_of(name)` = {slot start: (o, c)}; the rigs' world."""
    cal = XT.Calendar.xnys()
    sl = XT.slots(cal, a, b, size, parts)
    starts = np.array([s for s, _e in sl], dtype=np.int64)
    ends = np.array([e for _s, e in sl], dtype=np.int64)
    cube = np.full((len(names), len(starts), len(_world.FIELDS)), np.nan)
    import derivations as _dv
    for i, nm in enumerate(names):
        _dv.tick(i, len(names))                                   # the asking job's cancellation stops the build here
        got = candles_of(nm)
        for j, s in enumerate(starts.tolist()):
            if s in got:
                o, c = got[s]
                cube[i, j, _world.FIELDS.index("o")] = o
                cube[i, j, _world.FIELDS.index("c")] = c
                cube[i, j, _world.FIELDS.index("v")] = 1.0
    return _world.Matrix("rig", 0.0, size, tuple(parts), int(a), int(b), list(names), starts, ends, _world.FIELDS, cube, None, 0,
                         np.ones((len(names), len(starts)), dtype=bool), np.arange(len(starts)), False)


def _selftest():
    """The line by hand on matrices built in memory: the rebalanced line, 100 at the birth candle's end, bought and held with its
    past, the inside rule at a finer size (a member not yet traded in the candle under way counts for nothing; the finer candle ending
    where the recipe's candle ends reads its level), a coarser size reading the path's value, and the engine's records equal to the
    columns."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    cal = XT.Calendar.xnys()
    day = XT.size_named(1, "day")
    d0 = XT.et("2025-01-02", "12:00")
    D = [XT.span(cal, d0, day)]
    for _k in range(5):
        D.append(XT.begun_from(cal, D[-1][1], day))               # six trading days: 01-02, 01-03, 01-06, 01-07, 01-08, 01-10
    S = [s for s, _e in D]
    px = {"A": [(10, 10), (16, 20), (25, 10), (10, 12), (12, 12), (12, 15)],      # A gaps up from its 01-03 close (20) to its 01-06 open (25): the birth-close base and a purchase-open one part here
          "B": [(50, 50), (40, 50), (50, 50), (50, 55), (55, 55), (55, 44)],
          "C": [(5, 5), (5, 5), (5, 6), None, (6, 6), (6, 3)]}
    of = lambda nm: {S[k]: v for k, v in enumerate(px[nm]) if v is not None}

    def fold(nm, size):                                           # the rig's candles of a coarser size from its trading days: the first open, the last close
        out = {}
        for s, (o, c) in sorted(of(nm).items()):
            w = XT.span(cal, s, size)[0]
            out[w] = (out[w][0], c) if w in out else (o, c)
        return out
    real = (_world.matrix, dq._load, dq._load_full, sel.members)
    fake_ds = {"matrix": {"starts": np.array(S, dtype=np.int64), "ends": np.array([e for _s, e in D], dtype=np.int64)}, "mtime": 1.0}
    _pre, open15, close15, _post = XT.parts_at(cal, S[2])          # 01-06's session: A trades in its 2nd and 4th quarter-hours, B in its 3rd, C never
    q15 = [s for s, _e in XT.slots(cal, open15, close15, "15m", _c.SESSION)]
    rows15 = {"A": {q15[1]: (21.0, 22.0), q15[3]: (18.0, 18.0)}, "B": {q15[2]: (48.0, 46.0)}, "C": {}}
    try:
        _world.matrix = lambda ds, kind, floor, size, a, b, parts, ids=None, flow=False: _rig_matrix(list(ids), size, a, b, parts, (lambda nm: rows15.get(nm, {})) if XT.nests(cal, size, day) and size != day else (lambda nm: fold(nm, size)))
        dq._load = lambda: fake_ds
        dq._load_full = lambda: fake_ds
        R = {"kind": "sector", "set": "sp500", "as_of": D[1][1] // 1_000_000, "name": "x", "res": day}   # chosen at 01-03's end: BORN there; bought at 01-06's open
        sel.members = lambda r: ["A", "B", "C"]
        b_end = D[5][1]
        cols = columns(R, "rebal", day, None, b_end, _c.SESSION)
        # the rebalanced steps: 01-02 -> 01-03: A 10->20 (+100%), B 50->50, C 5->5: mean 1/3 -> eq 100, 133.33; 01-03 -> 01-06: A 20->10 (-50%), B 0, C 5->6 (+20%): mean -0.1 -> 120;
        # 01-06 -> 01-07: C has no candle: A 10->12 (+20%), B 50->55 (+10%): mean 0.15 -> 138; 01-07 -> 01-08: A 0, B 0 (C's previous missing): 138; 01-08 -> 01-10: A +25%, B -20%, C -50%: mean -0.15 -> 117.3
        eq = [100.0, 100 * 4 / 3, 120.0, 138.0, 138.0, 117.3]
        want = [100.0 * v / eq[1] for v in eq]                       # A CIRCLE IS BORN AT ITS CLOSE: 100 at 01-03's end, the birth; A's gap to 25 at 01-06's open touches nothing
        got = cols["c"].tolist()
        chk("the rebalanced line at its recipe's size: compounded candle by candle over the members priced at both ends, 100 at the birth candle's end (01-03)",
            [round(v, 9) for v in got] == [round(v, 9) for v in want] and cols["start"].tolist() == S, (got, want))
        chk("its close and its open alone: no high, low or volume of its own", np.isnan(cols["h"]).all() and np.isnan(cols["l"]).all() and np.isnan(cols["v"]).all())
        by_o = dict(zip(cols["start"].tolist(), cols["o"].tolist()))
        # the level at 01-03's end is 100 (the birth), so 01-06's open is 100 x mean(25/20, 50/50, 5/5)
        chk("A GROUP'S OPEN IS ITS OWN LINE'S: the level before x the mean of each member's open / its close before, by hand (01-06: A gaps from 20 to 25)", abs(by_o[S[2]] - 100 * (25 / 20 + 50 / 50 + 5 / 5) / 3) < 1e-9, by_o)
        hc = columns(R, "hold", day, None, b_end, _c.SESSION)["c"].tolist()
        # held: one unit of each at the birth closes A 20, B 50, C 5 - 100 at 01-03; 01-06: (10/20 + 50/50 + 6/5) / 3 x 100 = 90 (A's open of 25 plays no part); 01-07: C keeps 6 -> (12/20 + 55/50 + 6/5)/3 = 96.67; 01-08: the same; 01-10: (15/20 + 44/50 + 3/5)/3 = 74.33
        held = [100.0, 90.0, 100 * (0.6 + 1.1 + 1.2) / 3, 100 * (0.6 + 1.1 + 1.2) / 3, 100 * (0.75 + 0.88 + 0.6) / 3]
        past = [100.0 * eq[0] / eq[1]]                                # before the birth: the rebalanced past, 100 at the birth
        chk("bought and held: one unit of every member at its birth close, 100 at the birth, a member without a candle kept at its last close, the rebalanced past before it",
            [round(v, 9) for v in hc] == [round(v, 9) for v in past + held], hc)
        # EACH MEMBER'S OWN LINE: 100 x its close / its birth close at every candle - all three 100 at 01-03 (the lines meet at the birth, where the line is 100);
        # 01-02: A 50, B 100, C 100; 01-06: A 50, B 100, C 120 (their mean 90 = the held line); 01-07: C has no candle, no point
        hm = columns(R, "hold", day, None, b_end, _c.SESSION)["m"]
        mA = [100 * c / 20 for _o, c in px["A"]]; mB = [100 * c / 50 for _o, c in px["B"]]; mC = [100 * v[1] / 5 if v else None for v in px["C"]]
        got_m = [[None if x != x else round(x, 9) for x in col] for col in hm.T.tolist()]
        chk("each member's own line: 100 x its close over its birth close at every candle, none where it has no candle; all 100 at the birth; held, their mean is the line from the next candle on",
            got_m == [[round(a_, 9), round(b_, 9), None if c_ is None else round(c_, 9)] for a_, b_, c_ in zip(mA, mB, mC)]
            and all(abs(float(np.sum(hm[:, k])) / 3 - hc[k]) < 1e-9 for k in (1, 2, 5)), (got_m, hc))
        rm = columns(R, "rebal", day, None, b_end, _c.SESSION)["m"]
        chk("rebalanced, the members' lines are the same (the line is 100 at the birth either way)", np.array_equal(np.nan_to_num(rm, nan=-1.0), np.nan_to_num(hm, nan=-1.0)))
        R2 = dict(R, as_of=D[5][1] // 1_000_000)                        # chosen at 01-10's end: born there, its purchase a candle the data has not opened
        um = columns(R2, "hold", day, None, b_end, _c.SESSION)
        chk("a circle chosen at the latest close, its purchase not yet opened: the line is 100 at that close, every member 100 there (the lines meet at the birth, on screen), and before it each is 100 x its close / its birth close (A at 01-02: 100 x 10 / 15)",
            abs(um["c"][5] - 100.0) < 1e-9 and all(abs(um["m"][i, 5] - 100.0) < 1e-9 for i in range(3)) and abs(um["m"][0, 0] - 100 * 10 / 15) < 1e-9
            and abs(um["c"][1] - 100 * eq[1] / eq[5]) < 1e-9, (um["c"].tolist(), um["m"].tolist()))
        m15 = columns(R, "hold", "15m", S[2], D[2][1], _c.SESSION)
        by_m = dict(zip(m15["start"].tolist(), [list(col) for col in m15["m"].T.tolist()]))
        isn = lambda v: v != v
        chk("inside the purchase candle at 15 minutes: a member's point where it has a candle (A 110 then 90, B 92), none elsewhere, C never",
            isn(by_m[q15[0]][0]) and isn(by_m[q15[0]][1]) and abs(by_m[q15[1]][0] - 110.0) < 1e-9 and isn(by_m[q15[1]][1]) and abs(by_m[q15[2]][1] - 92.0) < 1e-9
            and isn(by_m[q15[2]][0]) and abs(by_m[q15[3]][0] - 90.0) < 1e-9 and all(isn(v[2]) for v in by_m.values()), by_m)
        # INSIDE A CANDLE: 15-minute candles of 01-06 (the level at 01-03's end is 100, the birth; C's previous close 5, A's 20, B's 50)
        sc = 100.0 / eq[1]
        c15 = columns(R, "rebal", "15m", S[2], D[2][1], _c.SESSION)
        by = dict(zip(c15["start"].tolist(), c15["c"].tolist()))
        chk("inside the candle under way: before two members have traded in it, no value (the first quarter-hour none; the second A alone none)", q15[0] not in by and q15[1] not in by)
        chk("...in the third A (22) and B (46) have traded: 133.33 x mean(22/20, 46/50) x the scale; in the fourth A's 18 replaces its 22; C never trades, never counts; the value holds to the session's end",
            abs(by[q15[2]] - eq[1] * sc * ((22 / 20 + 46 / 50) / 2)) < 1e-9 and abs(by[q15[3]] - eq[1] * sc * ((18 / 20 + 46 / 50) / 2)) < 1e-9 and abs(by[q15[10]] - by[q15[3]]) < 1e-9, by)
        h15 = columns(R, "hold", "15m", S[2], D[2][1], _c.SESSION)
        hb = dict(zip(h15["start"].tolist(), h15["c"].tolist()))
        chk("held, inside the candle after the birth: 100 x the mean of last price / birth close over the members priced - the second quarter-hour A 22/20 with B and C at their last closes (50/50, 5/5): 103.33; the fourth (18/20 + 46/50 + 1)/3",
            abs(hb[q15[1]] - 100 * (22 / 20 + 1 + 1) / 3) < 1e-9 and abs(hb[q15[3]] - 100 * (18 / 20 + 46 / 50 + 1) / 3) < 1e-9, hb)
        wk = columns(R, "rebal", "1W", None, b_end, _c.SESSION)
        chk("a coarser size reads the path's value at its candles' ends (the week of 01-02 .. 01-03 ends at 01-03's level, the next at 01-10's)",
            [round(v, 9) for v in wk["c"].tolist()] == [round(want[1], 9), round(want[5], 9)], wk["c"].tolist())
        f_day, f_wk, f_15r, f_15h, f_r2 = first_moment(R, "rebal", day, _c.SESSION), first_moment(R, "rebal", "1W", _c.SESSION), first_moment(R, "rebal", "15m", _c.SESSION), first_moment(R, "hold", "15m", _c.SESSION), first_moment(R2, "hold", day, _c.SESSION)
        chk("THE LINE'S FIRST CANDLE OF A SIZE (first_moment): at the recipe's size the first candle with a level - 01-02, before the birth at 01-03's end (the line has its past); coarser, the week holding it; finer, the first candle of that size with a value (the rig's finer data begins on 01-06: rebalanced its third quarter-hour, held its first); a circle chosen at the latest close the same 01-02 - never the birth; each the whole history's first candle at that size",
            f_day == S[0] // 1_000_000 and f_wk == int(wk["start"][0]) // 1_000_000 and f_15r == q15[2] // 1_000_000 == int(c15["start"][0]) // 1_000_000
            and f_15h == q15[0] // 1_000_000 == int(columns(R, "hold", "15m", None, b_end, _c.SESSION)["start"][0]) // 1_000_000 and f_r2 == S[0] // 1_000_000,
            (f_day, f_wk, f_15r, f_15h, f_r2, S[0] // 1_000_000, q15[0] // 1_000_000, q15[2] // 1_000_000))
        R15 = dict(R, res="15m", as_of=q15[2] // 1_000_000)        # chosen from quarter-hour candles to the third one of 01-06: born there
        c2 = columns(R15, "rebal", "15m", S[2], D[2][1], _c.SESSION)
        chk("a recipe of quarter-hour candles makes a quarter-hour path: with no two members priced at consecutive candles there is no level (unknown is not zero)", not len(c2["c"]), c2["c"])
        known_was = _c.known_by
        stamp = ["the first reply"]
        try:
            _c.known_by = lambda t: (int(t), stamp[0])                 # the market's reply the slot under way's candles were read from
            _PATHS.clear()
            over1, over2 = path(R, "rebal", D[5][1], _c.SESSION), path(R, "rebal", D[5][1], _c.SESSION)
            stamp[0] = "the next reply"
            over3 = path(R, "rebal", D[5][1], _c.SESSION)
        finally:
            _c.known_by = known_was
            _PATHS.clear()
        chk("A PATH IS KEPT BY WHAT IT READ (2026-11-02): asked again with the same market reply, the same path (a 257-name lineage's had been built for every ask - 144 times in a run); with the next reply, built again",
            over1 is over2 and over3 is not over1)
        recs = records(R, "rebal")
        chk("the engine's records: one at the recipe's size, one at the finest; the first's candles equal the columns", [r_.size for r_ in recs] == [day, _c.FINEST]
            and recs[0].read(cal.index("2025-01-02"), cal.index("2025-01-10"))["c"].tolist() == got)
        chk("the record at the recipe's size begins at the first candle with a level (01-02); the finest begins at the candle after it (01-03) - the inside rule reads the level before its candle, so a run at a finer size starts there and never asks a day the line cannot price",
            recs[0].first() == cal.index("2025-01-02") and recs[1].first() == cal.index("2025-01-03") and recs[1].held(cal.index("2025-01-02"), cal.index("2025-01-02")) == set(), (recs[0].first(), recs[1].first()))
    finally:
        _world.matrix, dq._load, dq._load_full, sel.members = real
        _PATHS.clear()
        _FIRSTS.clear()
    tv = np.array([[1.0, 2.0, np.nan], [3.0, np.nan, np.nan]])
    tm = np.array([[True, True, True], [True, False, True]])
    ts, tmn = take(tv, tm, "sum"), take(tv, tm, "mean")
    try:
        take(tv, tm, "median")
        refused = False
    except ValueError:
        refused = True
    chk("A LINE THE GROUP TAKES FROM ITS MEMBERS (2026-11-02): over the members in force with a value - the sum 4, 2 (the second not in force), none; the mean 2, 2, none; any other way refused",
        ts[:2].tolist() == [4.0, 2.0] and np.isnan(ts[2]) and tmn[:2].tolist() == [2.0, 2.0] and np.isnan(tmn[2]) and refused, (ts, tmn))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
