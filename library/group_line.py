"""THE LINE OF A GROUP (the world program's step 4b, 2026-10-13): a ranked basket, a co-move cluster or a sector - a recipe
(library/selection.py) - drawn, read by indicators and traded as ONE closes-only series, built from the world matrix by one rule at
every candle size.

  THE PATH. The group was chosen from candles of its recipe's size (`res`) ended by its moment; THE CIRCLE IS BORN AT ITS CLOSE:
  the candle holding that moment, or ending at it - the last one begun before it - is its birth candle, and its
  line is 100 at that candle's end (a day's candle runs to midnight under the cut while its session closes at 16:00: the day the cursor
  stands on is known at its close and is the birth, never the day before). Its line is REBALANCED AT EACH CANDLE
  OF THAT SIZE: at every candle's end the level is the previous end's level times the mean of the members' close / previous close over
  the members priced at both (fewer than two: no value; the next candle compounds from the level held), the whole path scaled so the
  birth candle's end reads 100 (the line carries its whole past: prices before the basket existed are not
  forward-looking, only trading there would be). THE AVERAGING (`avg`, one of AVGS, travelling with the group
  wherever its line is read): 'rebal' the rebalanced line above; 'members' rebalanced when its members change - equal weights set at each
  re-forming, held between (a group chosen at a moment has its birth for its only re-forming: bought and held); 'hold' BOUGHT AND HELD
  (`hold`): one unit of every member priced at the birth, each worth 100
  there; from the next candle on, 100 times the mean of each member's last price / its birth close (a member that stops trading keeps
  its last close); before and at the birth, the rebalanced past scaled to 100 at the birth. The purchase - the open of the first candle
  of the recipe's size beginning at or after the moment, whatever candle the basket was built
  from - is the first TRADE in the instrument, the engine's and the book's, never the line's origin: a circle chosen at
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
    return _cells_of(_world.matrix(ds, "full", dq.FLOOR, size, int(a), int(b), parts, ids=list(ids)))


def _cells_of(M):
    """The members' candles a matrix read holds, as _cells gives them."""
    if not M.m:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros((0, 0)), np.zeros((0, 0)), []
    return np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64), M.vals("o", 0, M.m), M.vals("c", 0, M.m), list(M.ids)


def _mean_ratio(num, den, ok):
    """The mean of num / den over the members where `ok`, per slot; NaN where fewer than two."""
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(ok, num / np.where(ok, den, 1.0), 0.0)
    cnt = ok.sum(axis=0)
    return np.where(cnt >= 2, r.sum(axis=0) / np.maximum(cnt, 1), np.nan)


def is_group(n):
    """WHETHER n NAMES ARE A GROUP: whether a line can be made of them, asked of the line's own arithmetic (_mean_ratio over n members, every
    one priced) - so an asker writes no number of its own, and what it offers is what has a line."""
    one = np.ones((int(n), 1))
    return bool(np.isfinite(_mean_ratio(one, one, one > 0))[0])


AVGS = ("rebal", "members", "hold")                    # A GROUP'S AVERAGING (2026-11-02): rebalanced each candle, rebalanced when its members change, bought and held


def check_avg(avg):
    """A group's averaging, refused by name when it is none of the three."""
    if avg not in AVGS:
        raise ValueError("a group's line is rebalanced each candle (rebal), rebalanced when its members change (members) or bought and held (hold), not %r" % (avg,))
    return avg


def period_at(births, t):
    """THE PERIOD IN FORCE AT A MOMENT - the one rule of a group's members over time: the index of the last birth at or before each moment
    of `t` (epoch ns, a number or an array), -1 before the first. A candle reads the period in force at its start; the moment a chart is
    chosen at (its header) reads the period in force there - the same rule at two moments."""
    return np.searchsorted(np.asarray(births, dtype=np.int64), np.asarray(t, dtype=np.int64), side="right") - 1


class Members:
    """THE GROUP'S MEMBERS AT ITS RECIPE'S SIZE over the whole history to the moment b - what every reading of the group reads, whatever it
    follows: the ids chosen (`ids`) and those with candles (`names`), the candles' starts and ends, the members' opens and closes (n x m),
    each one's last close by each candle's end (`last`, NaN before its first), the moment the group is chosen (`born_at`) and the candle
    holding it (`b0`, its birth; None when its history holds none), and the members in force over each candle (`mask`). It holds no
    averaging: a holding is built on it (Path), the geometric average read from it (geo_kept). A group chosen at a moment holds its names
    at every candle, its past and after; a lineage's members are its periods' (lineage.LineageMembers)."""

    def __init__(self, ids, born_at, Mx):
        self._lay(ids, born_at, _cells_of(Mx))                       # the read members_read made, handed on: the line's candles in the world as it stands (today's units; the members were chosen as of the recipe's moment)

    def _lay(self, ids, born_at, cells):
        """The candles read, and what follows from them alone: each member's last close, the birth candle, the members in force."""
        self.ids, self.born_at = ids, born_at
        self.starts, self.ends, self.O, self.C, self.names = cells
        C = np.asarray(self.C, dtype=np.float64)
        fi = _ffill_index(C)
        self.last = np.where(fi >= 0, np.take_along_axis(C, np.maximum(fi, 0), axis=1), np.nan)   # each member's last close by each candle's end (NaN before its first)
        b0 = int(np.searchsorted(self.starts, self.born_at, side="left")) - 1   # THE BIRTH: the candle of the recipe's size holding the moment the group was chosen, or ending at it - the last one begun before it (a day's candle runs to midnight under the cut while its session closes at 16:00, and the moment is the session's close: the day the cursor stands on, known at its close, not the day before)
        self.b0 = b0 if 0 <= b0 < C.shape[1] else None
        self.mask = self.members_at(self.starts, self.ends)[1]

    def periods(self):
        """THE MEMBERS OVER TIME: [(the moment they take effect, their names)] - a group chosen at a moment holds its names from its birth."""
        return [(int(self.born_at), list(self.names))]

    def members_at(self, starts, ends):
        """THE MEMBERS IN FORCE AT EACH CANDLE of `starts` / `ends` (epoch ns): (names, names x candles) - a group chosen at a moment holds
        its names at every candle (the basket is those names, its past and after)."""
        return list(self.names), np.ones((len(self.names), len(starts)), dtype=bool)

    def at(self, t):
        """THE MEMBERS IN FORCE AT THE MOMENT t (epoch ns) by the one rule (period_at; before the first birth, the first members, as the
        line has them): (the birth they take effect from, their names)."""
        P = self.periods()
        return P[max(int(period_at([b_ for b_, _m in P], t)), 0)]

    def unshown(self, t):
        """A CHANGE NO CANDLE HAS SHOWN YET: the members in force at the moment t (the header's) born after the last candle began - that
        candle, and every one before it, reads an older period, so no candle can draw it -> None, or {"at": their birth (ns), "left": the
        names the last candle read that are out, "joined": the names in that it did not read}."""
        if not len(self.starts):
            return None
        b_t, now = self.at(t)
        b_l, last = self.at(int(self.starts[-1]))
        if b_t <= b_l:
            return None
        return {"at": int(b_t), "left": [x for x in last if x not in now], "joined": [x for x in now if x not in last]}

    def held_by(self, cands):
        """WHO HELD EACH NAME WHERE IT IS NOT IN FORCE, at the candles of the recipe's size `cands` (indexes): (words, names x candles - the
        index of its words, -1 where it is in force). A group chosen at a moment - a cluster as of a moment, a sector, a ranked box, a
        supercluster - holds its names at every candle, its past and after: none is ever out of it, so none needs words."""
        return [], np.full((len(self.names), len(cands)), -1, dtype=np.int64)

    @property
    def nbytes(self):
        """What the members hold in memory: their arrays and their names."""
        return sum(int(x.nbytes) for x in vars(self).values() if isinstance(x, np.ndarray)) + sys.getsizeof(self.ids) + sys.getsizeof(self.names)


def member_base(C, L, b0):
    """EACH NAME'S BASE IN THE LINE'S UNITS - what has no information enters no calculation, and what is derived represents the world and
    is continuous: a name's line is its own closes carried from the first candle of the recipe's size, from the birth on, where the name
    has a close and the line has a value - its close there (mbase) and the line's value there (mref). A name priced at the birth begins
    there at 100, where the line is 100; a name first priced later begins on the group's line at its first candle and moves with its own
    closes from there; none has a level of its own made up, and none jumps. A name with no such candle has no base (NaN): no line.
    C: names x candles of the recipe's size, L: the line at their ends, b0: the birth candle (None: no birth)."""
    n = C.shape[0]
    mbase, mref = np.full(n, np.nan), np.full(n, np.nan)
    if b0 is None:
        return mbase, mref
    with np.errstate(invalid="ignore"):
        known = (C[:, b0:] > 0) & (L[b0:] == L[b0:])[None, :]
    j = np.argmax(known, axis=1)
    rows = np.flatnonzero(known[np.arange(n), j])
    mbase[rows] = C[rows, b0 + j[rows]]
    mref[rows] = L[b0 + j[rows]]
    return mbase, mref


class Path:
    """THE LINE AT ITS RECIPE'S SIZE over the whole history to the moment b, a holding built on the group's members (Members, read from
    them, never a second reading): the level at each candle's end (`L`, NaN where none), and what the inside rule needs - the rebalanced
    levels before scaling (`eq`), the scale (`scale`), the members bought and their base closes (`base`, NaN for a member not bought) and
    `hold`."""

    def _on(self, M):
        """The members this line is built on, and their facts as the line's own names."""
        self.M = M
        self.ids, self.names, self.born_at, self.b0 = M.ids, M.names, M.born_at, M.b0
        self.starts, self.ends, self.O, self.C, self.last = M.starts, M.ends, M.O, M.C, M.last

    def __init__(self, M, avg):
        self._on(M)
        self.avg = check_avg(avg)
        self.hold = self.avg in ("hold", "members")                   # a group chosen at a moment: its birth is its only re-forming - rebalanced when its members change is bought and held
        C = self.C
        n, m = C.shape
        prev, cur = np.asarray(self.last, dtype=np.float64)[:, :-1], C[:, 1:]
        ok = _world.counted(M.mask[:, 1:], cur) & (prev > 0) & (cur > 0)   # WHAT HAS NO INFORMATION ENTERS NO CALCULATION (world.counted): a member counts at a candle it has, its change since its last close - a return's whole change, once
        mean = _mean_ratio(cur, prev, ok)                             # the step from each candle's end to the next
        valid = ~np.isnan(mean)
        eq = np.full(m, np.nan)
        if valid.any():
            g = np.cumprod(np.where(valid, np.nan_to_num(mean, nan=1.0), 1.0))   # the mean of close / previous close is the step's factor
            eq[1:] = np.where(valid, 100.0 * g, np.nan)
            eq[int(np.argmax(valid))] = 100.0                         # the compounding's own base: the end before the first step with two members priced
        self.eq = eq
        b0 = self.b0
        self.base = np.full(n, np.nan)                               # held: each member's birth close (NaN: not priced at the birth - the line never takes it on)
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
        # EACH MEMBER'S OWN LINE IN THE LINE'S UNITS (the members drawn beside the average, on one axis, met at the birth): its own closes
        # carried from its base (member_base) - a point wherever it has a candle, before the birth and after; held, the line is the mean of
        # the members priced at the birth from the next candle on.
        self.mbase, self.mref = member_base(C, L, b0)

    def periods(self):
        """THE MEMBERS OVER TIME: its members' (Members.periods)."""
        return self.M.periods()

    def held(self, q):
        """Is candle q of the recipe's size inside a held stretch - its value the members' last prices against a base close, not a
        rebalanced step (the inside rule reads it so)."""
        return self.hold and self.b0 is not None and q > self.b0

    def members_at(self, starts, ends):
        """THE MEMBERS IN FORCE AT EACH CANDLE of `starts` / `ends`: its members' (Members.members_at)."""
        return self.M.members_at(starts, ends)

    @property
    def nbytes(self):
        """What the path holds in memory: its arrays - its members' among them, held while it is - and its names."""
        return sum(int(x.nbytes) for x in vars(self).values() if isinstance(x, np.ndarray)) + sys.getsizeof(self.ids) + sys.getsizeof(self.names)

    def inside(self, q, px):
        """The value inside candle q of the recipe's size: `px` each member's last price (n x k), NaN where it has none to count - who
        counts is world.counted's."""
        cnt = _world.counted(self.M.mask[:, q][:, None], px)
        if self.hold and self.b0 is not None and q > self.b0:
            okh = cnt & ~np.isnan(self.base)[:, None]
            return _mean_ratio(px, self.base[:, None], okh) * 100.0
        if q < 1 or self.eq[q - 1] != self.eq[q - 1] or self.scale != self.scale:
            return np.full(px.shape[1], np.nan)
        ref = np.asarray(self.last, dtype=np.float64)[:, q - 1]       # each member's last close by the candle before: one back from a gap enters its whole change since
        okr = cnt & (ref > 0)[:, None]
        return self.eq[q - 1] * self.scale * _mean_ratio(px, ref[:, None], okr)


PATHS_BUDGET = 512 * 1024 ** 2                                   # bytes of the lines' paths kept in memory
_PATHS = Memo(budget=PATHS_BUDGET, weigh=lambda P: P.nbytes)     # (what its members read, avg) -> its Path (memo.py: the request threads share it; bounded by its bytes alone - a count evicted a stack's own lines)
_MEMBERS = Memo(budget=PATHS_BUDGET, weigh=lambda M: M.nbytes)   # what they read (members_read) -> its Members: no averaging in the key - every line of the group is built on, or read from, the one
_FIRSTS = Memo(256)                                              # (what its members read, avg, size, parts) -> the line's first candle of that size (first_moment)
_MISS = object()


def members_read(recipe, b, parts):
    """WHAT A GROUP'S MEMBERS READ (A KEPT DERIVATION IS KEYED BY WHAT IT READ), READ ONCE: {"id": its identity, "make": the members made from
    that read alone - never a second read}. A group's: its recipe, the names it chose and the moment it chose them (selection), and the
    members' candles at its size to the moment reached (world.set_id of the matrix read: the slot under way's candles are in it as the
    world answers them); a lineage's: its table's and its members' candles (lineage.members_read); a group's others: their group's read and
    the member taken out. Never the world's version: a world laid again with no cell moved reads the same."""
    r = sel.check(recipe)
    if r["kind"] == "others":
        of = members_read(r["of"], b, parts)
        return {"id": ("others", of["id"], r["member"]), "make": lambda: _Less(_kept_members(of), r["member"])}
    if r["kind"] == "lineage":                                          # THE LINEAGE'S MEMBERS (2026-10-30, library/lineage.py): the members of each period
        import lineage as _ln
        return _ln.members_read(r, b, parts)
    ds = dq._load()
    ids, born_at = sel.members(r), sel.born(r)
    Mx = _world.matrix(ds, "full", dq.FLOOR, r["res"], int(ds["matrix"]["starts"][0]), int(b), parts, ids=list(ids))
    return {"id": ("group", sel.encode(r), tuple(parts), int(b), tuple(ids), int(born_at), _world.set_id(Mx)), "make": lambda: Members(ids, born_at, Mx)}


def _kept_members(read):
    """The members a read makes, kept once by its identity (M.read_id: what every derivation built on them is kept by)."""
    hit = _MEMBERS.get(read["id"])
    if hit is not None:
        return hit
    M = read["make"]()
    M.read_id = read["id"]
    return _MEMBERS.put(read["id"], M)


def members_of(recipe, b, parts):
    """THE DOOR TO A GROUP'S MEMBERS (Members), kept once by what they read (members_read): a lineage's its periods' (lineage.LineageMembers),
    a group's others its group's less that member (_Less, a view of the one reading)."""
    return _kept_members(members_read(recipe, b, parts))


def header(recipe, parts=_c.SESSION):
    """WHAT A GROUP'S HEADER SAYS, read from the members both panes draw by (members_of at the moment the data reaches): the members in
    force at the moment its recipe is chosen at (Members.at) and the change at that moment no candle has shown yet (Members.unshown) ->
    {"members", "since": their birth (ms), "unshown": None or {"at" (ms), "left", "joined"}}."""
    r = sel.check(recipe)
    M = members_of(r, XT.reach(XT.Calendar.xnys(), XT.now_ns(), r["res"]), parts)
    since, names = M.at(sel.chosen(r))
    u = M.unshown(sel.chosen(r))
    return {"members": list(names), "since": int(since) // 1_000_000, "unshown": None if u is None else dict(u, at=u["at"] // 1_000_000)}


def path(recipe, avg, b, parts):
    r_ = sel.check(recipe)
    if r_["kind"] == "others":
        raise ValueError("a group's others are read by their geometric average, a measure no holding follows: they have no line by an averaging")
    M = members_of(r_, b, parts)
    key = (M.read_id, check_avg(avg))                                   # KEPT BY WHAT IT READ (2026-11-02): what its members read and the averaging it follows
    hit = _PATHS.get(key)
    if hit is not None:
        return hit
    if r_["kind"] == "lineage":                                         # THE LINEAGE'S PATH (2026-10-30, library/lineage.py): the same shape, the members of each period
        import lineage as _ln
        P = _ln.LineagePath(M, avg)
    else:
        P = Path(M, avg)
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
                inside[sel_] = P.inside(int(qq), last[:, sel_])
            else:
                inside[sel_] = P.inside(int(qq), np.where(traded, px, np.nan)[:, sel_])   # a member's price inside the candle under way, none where it has no record there
        vals = np.where(under, inside, vals)
    opens = _line_opens(P, starts, ends, O, C)
    keep = show & ~np.isnan(vals)
    lev = np.zeros((0, len(starts)))
    if C.shape[0] == len(P.mbase):
        with np.errstate(invalid="ignore", divide="ignore"):
            lev = np.where(C > 0, P.mref[:, None] * (C / P.mbase[:, None]), np.nan)   # each member's own line in the line's units (member_base) at this size's closes: a point where it has a candle; at its base's close the line's value exactly
    return _closes_only(starts[keep], ends[keep], vals[keep], lev[:, keep], names if lev.shape[0] == len(names) else [], opens[keep])


def _line_opens(P, starts, ends, O, C):
    """A GROUP'S OPEN IS ITS OWN LINE'S (a group has its close and its open, no high or low), AT EVERY CANDLE: the rule its close follows, over each member's open at that candle, or its last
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
            out[sel_] = P.inside(int(qq), held[:, sel_])
        else:
            out[sel_] = P.inside(int(qq), np.where(traded, px, np.nan)[:, sel_])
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
    ok = _world.counted(mask, vals)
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
    """A LINE A GROUP TAKES FROM ITS MEMBERS (amounts add up, rates average - rules.group_take) at the candles of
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
    return _c.dicts(columns(recipe, avg, size, t0, t1, parts), parts, t1)


def member_lines(recipe, avg, size, t0=None, t1=None, eth="0"):
    """THE MEMBERS' LINES (EACH MEMBER'S LINE BESIDE THE AVERAGE, 2026-10-27; a layer of its own 2026-10-30): each member's own line in the
    line's units at the candles of `size` over [t0, t1) - the same columns `candles` hands back for these arguments, so the arrays align
    with the candles by construction. {"members": the ids listed, in the arrays' order, "m": [[the level or None per candle] per member],
    and what _served serves beside them}."""
    parts, _pool = _c.parts_of_eth(eth)
    cols = columns(recipe, avg, size, t0, t1, parts)
    lev, ids = cols["m"], list(cols["ids"])
    vals = [[None if v != v else float(v) for v in lev[j].tolist()] for j in range(lev.shape[0])]
    r = sel.check(recipe)
    M = members_of(r, XT.reach(XT.Calendar.xnys(), XT.now_ns(), r["res"]), parts)   # the members the line is built on (columns' path): the one membership both panes draw by
    return _served(M, ids, cols["end"], vals)


_GEO = Memo(budget=PATHS_BUDGET, weigh=lambda v: sum(int(x.nbytes) for x in v if isinstance(x, np.ndarray)))   # the members' key -> the geometric accumulation at the recipe's candle ends


class _Less(Members):
    """A GROUP LESS ONE OF ITS MEMBERS (the members of the recipe {kind: 'others', of, member}): its group's members with that member's row
    taken out - a view of the one reading, never a second one. Read by the geometric average alone: a group's others have no holding."""

    def __init__(self, M, member):
        keep = [i for i, t in enumerate(M.names) if t != member]
        if len(keep) == len(M.names):
            raise ValueError("%s is no member of the group" % member)
        self._M, self._keep, self._member = M, np.asarray(keep, dtype=np.int64), member
        self.ids = [t for t in M.ids if t != member]
        self.names = [M.names[i] for i in keep]
        self.starts, self.ends, self.born_at, self.b0 = M.starts, M.ends, M.born_at, M.b0
        self.O, self.C, self.last = (np.asarray(x, dtype=np.float64)[self._keep] for x in (M.O, M.C, M.last))
        self.mask = M.mask[self._keep]

    def periods(self):
        return [(b_, [t for t in names if t != self._member]) for b_, names in self._M.periods()]

    def members_at(self, starts, ends):
        _n, mask = self._M.members_at(starts, ends)
        return list(self.names), mask[self._keep]

    def held_by(self, cands):
        words, idx = self._M.held_by(cands)
        return words, idx[self._keep]


def _geo_steps(M):
    """THE GEOMETRIC AVERAGE'S STEPS AT THE RECIPE'S CANDLE ENDS: (lev, d, ok) - n x R each. lev: each member's log level at each end, the log
    of its last close there (NaN before its first: a member enters at its first close, and keeps its last one - a level is a level); ok:
    counted in the step into each end - in force over its candle (Members.mask: the group's one rule, whatever it follows) with a level at
    the end before it; d: its log change over it. The mean of log changes over a fixed set telescopes, so no candle of the recipe's size is
    a step of its own: only the moments the set changes are."""
    with np.errstate(divide="ignore", invalid="ignore"):
        lev = np.log(np.asarray(M.last, dtype=np.float64))
    n, R = lev.shape
    ok = np.zeros((n, R), dtype=bool)
    d = np.zeros((n, R))
    ok[:, 1:] = _world.counted(M.mask[:, 1:], np.asarray(M.C, dtype=np.float64)[:, 1:]) & ~np.isnan(lev[:, :-1])   # a candle the member has (world.counted), a level before it
    d[:, 1:] = np.where(ok[:, 1:], lev[:, 1:] - lev[:, :-1], 0.0)
    return lev, d, ok


def _mean_of(d, ok, less):
    """The mean of the members' log changes, per end: of all of them counted (less False: R), or of all but each member (less True: n x R) -
    the sum less its own row over the count less itself. None counted: no step (the average holds), and no value there."""
    S, cnt = d.sum(axis=0), ok.sum(axis=0)
    if not less:
        return np.where(cnt > 0, S / np.maximum(cnt, 1), 0.0), cnt > 0
    rest = cnt[None, :] - ok
    return np.where(rest > 0, (S[None, :] - d) / np.maximum(rest, 1), 0.0), rest > 0


def geo_kept(recipe, parts=_c.SESSION):
    """A GROUP'S GEOMETRIC AVERAGE AT ITS RECIPE'S CANDLE ENDS - a measure read from its members (members_of, which no averaging keys) and
    kept by what they read: (M, lev, A, Aless, beside). A: the accumulated mean of the members' log changes (R), 0 at the first end, where
    the accumulation begins; Aless: each member's others' (n x R); beside: whether at some end two members stand in force with a level -
    whether there are ever others to divide by. A line read from it is 100 at the group's birth, as every group line (_at_birth). The
    members of a group's others ({kind: 'others'}) are its group's less that member (_Less): their own A is the group's Aless row by
    construction - the seam rig asserts it."""
    r = sel.check(recipe)
    b = XT.reach(XT.Calendar.xnys(), XT.now_ns(), r["res"])
    M = members_of(r, b, parts)
    key = M.read_id                                                     # what its members read
    hit = _GEO.get(key)
    if hit is None:
        lev, d, ok = _geo_steps(M)
        step, _h = _mean_of(d, ok, False)
        stepl, _hl = _mean_of(d, ok, True)
        priced = _world.counted(M.mask, lev)
        hit = _GEO.put(key, (lev, np.cumsum(step), np.cumsum(stepl, axis=1), bool((priced.sum(axis=0) >= 2).any())))
    return (M,) + tuple(hit)


def others_word(recipe, parts=_c.SESSION):
    """THE MENU'S WORD FOR EACH MEMBER ÷ THE OTHERS, a fact of the group's recipe born with its membership: None when at some candle end of
    its history two members stand in force with a level - each has the other to divide by; else why, in words."""
    return None if geo_kept(recipe, parts)[-1] else "no member of this group ever stands beside another: there are no others to divide by"


def _at_birth(M, A, less):
    """The accumulation at the group's birth candle: a line read from it is 100 there, as every group line. A group whose line has a candle
    has its birth among its candles (columns lays none before the line has a level); one without has no line to scale."""
    if M.b0 is None:
        raise ValueError("the group's birth is not among its candles: it has no line")
    return A[:, M.b0] if less else A[M.b0]


def _over(M, en):
    """THE CANDLE OF THE RECIPE'S SIZE WHOSE MEMBERS ARE IN FORCE OVER EACH CHART CANDLE ending at `en` (a group's line's candles, columns):
    the one under way there, else the one ending there (past the last, the last) -> (j: the last one ended by each end; under: whether one
    is under way there; over)."""
    starts_r, ends_r = np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64)
    en = np.asarray(en, dtype=np.int64)
    j = np.searchsorted(ends_r, en, side="right") - 1                    # the last candle of the recipe's size ended by each chart candle's end
    if (j < 0).any():
        raise ValueError("a candle of the group's line ends before its first candle of its recipe's size ends: none is laid there")
    under = j + 1 < len(ends_r)
    under[under] = starts_r[(j + 1)[under]] < en[under]                  # a candle of the recipe's size begun before the chart candle's end, not ended by it
    return j, under, np.where(under, j + 1, j)


def in_force(M, en):
    """A NAME IN FORCE OVER EACH CHART CANDLE ending at `en`: the group's one membership (Members.mask) at the candle of the recipe's size
    whose members are in force there (_over) -> names x candles, M.names' order. The one fact both panes draw by - solid where it holds,
    dotted where not - a member's own line and its line over the others alike."""
    return M.mask[:, _over(M, en)[2]]


def out_words(M, en, force):
    """WHO HELD A NAME WHERE IT IS NOT IN FORCE, at each chart candle ending at `en` (force: in_force there): the group of the same grouping
    holding it then, in that grouping's own words, or words that none did (Members.held_by) -> (words, names x candles: the index of its
    words, -1 where it is in force)."""
    words, idx = M.held_by(_over(M, en)[2])
    return words, np.where(force, -1, idx)


def _served(M, ids, en, vals):
    """A GROUP'S LAYER AS SERVED, one rule for the members' lines and each member over the others: `ids` the names the layer made, `vals`
    their values at the candles ending at `en` (None: no value). LISTED MEANS COUNTED AT SOME CANDLE OF THE STRETCH ASKED: a name is listed
    where it is in the group by its own rule and has a value of the layer at one candle at least (world.counted - what has no information
    enters no calculation, and a name never counted in the stretch is no name of it). Per listed name per candle: "in" - 1 in force, 0 not,
    None where it has no value; "by" - where it is not in force, the index of the words of whoever held it then, else None; "held" - those
    words (in_force, out_words). -> {"members", "m", "in", "by", "held"}."""
    if not len(en):
        return {"members": [], "m": [], "in": [], "by": [], "held": []}
    force = in_force(M, en)
    row = {t: i for i, t in enumerate(M.names)}
    rows = [row[t] for t in ids]
    V = np.asarray([[np.nan if x is None else x for x in v] for v in vals], dtype=np.float64).reshape(len(ids), len(en))
    keep = np.flatnonzero(_world.counted(force[rows], V).any(axis=1)).tolist()
    words, by = out_words(M, en, force)
    ins, bys = [], []
    for j in keep:
        i, v = rows[j], vals[j]
        ins.append([None if v[c] is None else (1 if force[i, c] else 0) for c in range(len(en))])
        bys.append([None if (v[c] is None or by[i, c] < 0) else int(by[i, c]) for c in range(len(en))])
    return {"members": [ids[j] for j in keep], "m": [vals[j] for j in keep], "in": ins, "by": bys, "held": words}


def _geo_chart(M, lev, A, size, st, en, parts, less):
    """The geometric average's log at the chart's candle ends `en` - the candles of `size` the group's line is laid on (columns) - with each
    member's own close there. At an end where no candle of the recipe's size is under way (columns' rule): its value at the last end of the
    recipe's size by then (A). Inside one under way: that, plus the mean, over the members in force over it with a level where it began
    (less one's own row, when less), of each one's log change since - its last close by the chart candle's end against that level (one with
    no record since enters no change: world.counted). It has a value where a member in force there (another one, when less) has a level by that end.
    -> (avg_log: k, or n x k when less; own n x k: a name's own close where it has a candle, in force or not - ONE DEFINITION FOR A MEMBER
    AND A NAME OUT OF FORCE: a name is never among its own others, so the others' average it is read against is the same series whether it
    is in force or not, and its line runs on through a seam; NaN where it has no candle; has: k, or n x k when less; force: n x k)."""
    names, n = list(M.names), len(M.names)
    ends_r = np.asarray(M.ends, dtype=np.int64)
    en = np.asarray(en, dtype=np.int64)
    j, under, over = _over(M, en)                                        # the candle of the recipe's size whose members are in force there
    _s, e_, _O, Cc, got = _cells(dq._load(), names, size, min(int(st[0]), int(ends_r[j[0]])), int(en[-1]), parts)   # the members' candles of `size`, from the first end a change is read from
    e_ = np.asarray(e_, dtype=np.int64)
    at = np.searchsorted(e_, en, side="right") - 1                       # the members' candle of `size` that is each chart candle
    if (at < 0).any() or not np.array_equal(e_[at], en):
        raise ValueError("the group's line is laid on its members' candles of its size: a candle of it is none of theirs")
    row = {t: i for i, t in enumerate(got)}
    C = np.full((n, len(e_)), np.nan)
    for i, t in enumerate(names):
        if t in row:
            C[i] = Cc[row[t]]
    seen = np.concatenate([np.zeros((n, 1), dtype=np.int64), np.cumsum(~np.isnan(C), axis=1)], axis=1)   # each member's closes counted through each candle of `size`
    since = seen[:, at + 1] > seen[:, np.searchsorted(e_, ends_r[j], side="right")]   # a close since the last end of the recipe's size, by the chart candle's end
    fi = _ffill_index(C)
    lastc = np.where(fi >= 0, np.take_along_axis(C, np.maximum(fi, 0), axis=1), np.nan)[:, at]
    base = lev[:, j]
    with np.errstate(divide="ignore", invalid="ignore"):
        now = np.where(since, np.log(lastc), base)
    force = M.mask[:, over]
    ok = _world.counted(force, np.where(since, lastc, np.nan)) & under[None, :] & ~np.isnan(base)   # a member with no record since its level enters no change (world.counted)
    within, _counted = _mean_of(np.where(ok, now - base, 0.0), ok, less)
    priced = force & (~np.isnan(base) | since)
    has = (priced.sum(axis=0)[None, :] - priced) > 0 if less else priced.sum(axis=0) > 0
    return (A[:, j] if less else A[j]) + within, C[:, at], has, force


def geo_line(recipe, size, st, en, parts=_c.SESSION):
    """THE GEOMETRIC AVERAGE AS A LINE, laid at the chart's candles of `size` (starts st, ends en: a group's line's candles, columns): 100 x
    exp of its log average less its value at the group's birth, NaN where it has none - the others' line of a member when the recipe is
    {kind: 'others'}. A measure read from the members (geo_kept): no averaging names it."""
    M, lev, A, _Al, _beside = geo_kept(recipe, parts)
    if not len(en):
        return np.zeros(0)
    avg_log, _own, has, _force = _geo_chart(M, lev, A, size, st, en, parts, False)
    return np.where(has, 100.0 * np.exp(avg_log - _at_birth(M, A, False)), np.nan)


def _ranks_read(line):
    """A RANK READS WHAT HAS NO SCALE, HERE WHERE A MEMBER'S PLACE IS MADE: every rank a member's line holds, at any depth, asked of the one
    owner (rules.rank_refusal); one that orders the members by their share prices refused in its words."""
    import indicators as _ind
    import rules as _rl
    for _key, name, inner in _ind.member_places(line):
        if name == "rank":
            no = _rl.rank_refusal(inner)
            if no:
                raise ValueError(no)
        if name in _ind.EXTREMES:
            no = _rl.across_refusal(inner, name)
            if no:
                raise ValueError(no)
        _ranks_read(inner)


EXTREME_ALONE = "the highest or the lowest among the members is read as it stands, one fact of the group: %s - read an average or a place of it on the row that reads it"


def _across(R):
    """THE HIGHEST OR THE LOWEST AMONG THE MEMBERS OF A LINE WRITTEN FOR EACH MEMBER - a fact of the GROUP at each candle, from what was known at its close: `inner` read for every member (each), the largest (highest) or smallest (lowest) of
    the values of the members the group holds at the candle's close (Members.members_at, the membership a place counts among) that have one (group_facts.extreme_among, the one definition); unknown where none has a value. The same series is
    served for every member listed (one fact of the group, the layer's own shape), so a row of the group and a row of a member read one value."""
    import group_facts as _gf
    en_v, M = R["en"], R["geo"][0]
    names = list(M.names)
    if not len(en_v):
        return _served(M, names, en_v, [[] for _ in names])
    E = each_made(dict(R, line=R["inner"], ext=None))
    V = np.full((len(names), len(en_v)), np.nan)
    for j, m in enumerate(E["members"]):
        V[names.index(m)] = [np.nan if x is None else x for x in E["m"][j]]
    _n, held = M.members_at(en_v, en_v + 1)
    end = "top" if R["ext"][0] == "highest" else "bottom"
    got = [_gf.extreme_among(np.where(held[:, c], V[:, c], np.nan), end) for c in range(len(en_v))]
    series = [None if x != x else float(x) for x in got]
    return _served(M, names, en_v, [list(series) for _ in names])


def each(recipe, avg, size, line, t0=None, t1=None, eth="0", end="top"):
    """EACH: A LINE WRITTEN FOR ONE NAME, MADE FOR EVERY MEMBER - at the candles of `size` the group's chart holds over [t0, t1) (columns on
    the same arguments: aligned by construction), `line` read for each member as on its own chart with the group on view as its group: its
    machine (indicators.member_machine) stepped over that member's own candles of `size` - a candle of its own, its fields the world's
    (open, high, low, close, volume, in the one candle's units) - with each member's leaves laid beside them: othersgeo, the geometric line
    of the group less it (the recipe {kind: 'others', of: the group, member}), computed for every member at once from the group's one sum
    less each one's own row (geo_kept, _geo_chart). A LINE READS AS FAR AS IT REACHES: a machine that reaches back n candles is stepped over
    each member's own last n - 1 candles before the view and the view's (indicators.reach); one whose reach is its whole history from the
    group's first candle of its recipe's size. EVERY NAME OF THE GROUP AT EVERY CANDLE IT HAS ONE, in force or not (one definition: a name
    out of force is not among its others, so it never enters their average). None where the name has no candle of its own or the line no
    value. Each member ÷ the others is each(close~/~othersgeo). A MEMBER'S PLACE AMONG THE GROUP ON VIEW (rank(L), placed(L) inside each):
    at each candle, L for every member - stepped from its first candle, as a place reads every member's history - placed among the members
    the group holds at the candle's close (Members.members_at at the close: a lineage's period chosen there) with the one definition
    (group_facts.place_among), a field of each member's candle like othersgeo. `end`: the end the line's own place is counted from, when
    the line is a place (a rule reading it from the bottom: the same ordering, turned - the places inside it stay the top's). {"members":
    the ids listed, "m": members x candles, and what _served serves beside them: in, by, held}."""
    return each_made(each_read(recipe, avg, size, line, t0, t1, eth), end)


def each_read(recipe, avg, size, line, t0=None, t1=None, eth="0"):
    """WHAT each READS, READ ONCE (the identity a kept line is keyed by is this read's, handed on to the making - never a second read): the
    group's candles of `size` over [t0, t1) (columns), its members and their geometric average (geo_kept), how far the line reaches (None:
    its whole history - a place reads every member's line at the candle), and the members' own candles of `size` it steps over (the slots
    of the one cut: a line of one candle reads the view alone, one that reaches back from the group's first candle; None where the group
    has no candle there); `id`: world.set_id of that matrix - what a moved candle of a member at `size` moves, which the recipe's set at its
    own size (read_id) does not hold. A line among the members (highest / lowest) reads its inner line's."""
    import indicators as _ind
    parts, _pool = _c.parts_of_eth(eth)
    ext = _ind.extreme_of(line)
    inner = line if ext is None else ext[1]
    cols = columns(recipe, avg, size, t0, t1, parts)
    en_v = np.asarray(cols["end"], dtype=np.int64)
    geo = geo_kept(recipe, parts)
    M = geo[0]
    back = None if _ind.member_places(inner) else _ind.reach(inner)
    Mx = None
    if len(en_v):
        a = int(cols["start"][0]) if back == 1 else int(M.starts[0])
        Mx = _world.matrix(dq._load(), "full", dq.FLOOR, size, a, int(en_v[-1]), parts, ids=list(M.names))
    return {"size": size, "parts": parts, "line": line, "inner": inner, "ext": ext, "cols": cols, "en": en_v, "geo": geo, "back": back, "Mx": Mx, "id": "" if Mx is None else _world.set_id(Mx)}


def each_made(R, end="top"):
    """`R`'s line made for every member, from what each_read read (see each)."""
    import indicators as _ind
    line = R["line"]
    _ranks_read(line)
    if R["ext"] is not None:
        return _across(R)
    if any(name in _ind.EXTREMES for _key, name, _inner in _ind.member_places(line)):
        raise ValueError(EXTREME_ALONE % _ind.spoken(line))
    mm, kind, out = _ind.member_machine(line)
    places = bool(_ind.member_places(line))
    own_place = _ind.member_places(line)[0][0] if places and _ind.spec_name(_ind.split_of(line)[0]) in _ind.MEMBER_PLACES else None   # the line itself a place: the one `end` turns
    if end != "top" and own_place is None:
        raise ValueError("only a rank is counted from the bottom: %s" % _ind.spoken(line))
    en_v, (M, lev, _A, Aless, _beside), back, Mx = R["en"], R["geo"], R["back"], R["Mx"]
    size, parts = R["size"], R["parts"]
    names = list(M.names)
    if Mx is None:
        return _served(M, names, en_v, [[] for _ in names])
    st_x, en_x = np.asarray(Mx.starts, dtype=np.int64), np.asarray(Mx.ends, dtype=np.int64)
    row = {t: i for i, t in enumerate(Mx.ids)}
    def take(f):
        """The members' field of their own candles, names x slots in the members' order (one read of the field)."""
        V = np.asarray(Mx.vals(f, 0, Mx.m), dtype=np.float64)
        return np.asarray([V[row[t]] if t in row else np.full(Mx.m, np.nan) for t in names]).reshape(len(names), Mx.m)
    v0 = int(np.searchsorted(en_x, en_v[0]))
    if not np.array_equal(en_x[np.searchsorted(en_x, en_v)], en_v):
        raise ValueError("the view's candles are none of the members': a member's line cannot be laid on them")
    C_x = take("c")
    seen = (~np.isnan(C_x[:, v0:])).any(axis=1)                      # a member with no candle of its own in the view has no value there: nothing of it is stepped
    first = np.full(len(names), v0, dtype=np.int64)                   # each member's first candle stepped: the view's, or as far back as the line reaches
    if back != 1 and v0 > 0:
        had = ~np.isnan(C_x[:, :v0])
        nth = np.cumsum(had[:, ::-1], axis=1)                         # each member's own candles counted back from the view
        for i in np.flatnonzero(seen & had.any(axis=1)).tolist():
            if back is None or nth[i, -1] < back - 1:
                first[i] = int(np.argmax(had[i]))                     # its whole history: the line reaches it all, or it has fewer candles than the line reaches
            elif back > 1:
                first[i] = int(v0 - 1 - np.argmax(nth[i] >= back - 1))   # its own last back - 1 candles before the view
    if places:                                                        # every member stepped from its first candle, in view or not: each is among the others' places
        had_all = ~np.isnan(C_x)
        seen_all = had_all.any(axis=1)
        first = np.where(seen_all, np.argmax(had_all, axis=1), v0).astype(np.int64)
        s0 = int(first[seen_all].min()) if seen_all.any() else v0
    else:
        s0 = int(first[seen].min()) if seen.any() else v0
    keep = en_x[s0:] >= int(M.ends[0])                                # a candle ending before the group's first of its recipe's size has no others' average
    st, en = st_x[s0:][keep], en_x[s0:][keep]
    k = len(en)
    at_v = np.searchsorted(en, en_v)
    avg_log, own, has, _force = _geo_chart(M, lev, Aless, size, st, en, parts, True)
    fields = {"c": own, "othersgeo": np.where(has, 100.0 * np.exp(avg_log - _at_birth(M, Aless, True)[:, None]), np.nan)}
    if kind == "bar" and _ind.bars_read(line):                        # the member's other fields of its own candles, where the line reads them
        for f in ("o", "h", "l", "v", "vw"):
            fields[f] = take(f)[:, s0:][:, keep] / (1e6 if f == "v" else 1.0)   # the one candle's units (candles.dicts: a volume in millions of shares)
    if places:
        import group_facts as _gf
        _n, held = M.members_at(en, en + 1)                             # the members the group holds at each candle's close (a candle "begun" at its own close: the period chosen there)
        for f in ("o", "h", "l", "v", "vw"):                            # the line a place orders by may read the member's other fields
            fields.setdefault(f, take(f)[:, s0:][:, keep] / (1e6 if f == "v" else 1.0))

    def run(text, fields):
        """`text` read for every member over the candles stepped (members x k, NaN: none), its places among the group made first."""
        f_ = dict(fields)
        for key, name, inner in _ind.member_places(text):
            V = run(inner, fields)
            P = np.full(V.shape, np.nan)
            for c in range(V.shape[1]):
                at, placed = _gf.place_among(np.where(held[:, c], V[:, c], np.nan), end=end if key == own_place else "top")
                if name == "rank":
                    P[:, c] = at
                else:
                    P[held[:, c], c] = np.where(placed[held[:, c]] > 0, placed[held[:, c]], np.nan)
            f_[key] = P
        mt, kt, ot = _ind.member_machine(text)
        keys = list(f_)
        V = np.full((len(names), k), np.nan)
        for i in range(len(names)):
            if not (seen_all[i] if places else seen[i]):
                continue
            cs = np.flatnonzero(~np.isnan(own[i]) & (en >= en_x[first[i]])).tolist()   # its own candles alone, from its first stepped: nothing is stepped where it has none
            fed = f_["c"][i, cs].tolist() if kt == "c" else [{f: (None if f_[f][i, c] != f_[f][i, c] else float(f_[f][i, c])) for f in keys} for c in cs]
            got = _ind.over([(mt.copy(), ot)], fed)                        # the one stepping (indicators.over): a step is a value
            V[i, cs] = [np.nan if v is None else float(v) for v in got]
        return V
    V = run(line, fields)
    vals = [[None] * len(en_v) if not seen[i] else [None if V[i, c] != V[i, c] else float(V[i, c]) for c in at_v.tolist()] for i in range(len(names))]
    return _served(M, names, en_v, vals)


def first_moment(recipe, avg, size, parts=_c.SESSION, rows=None, t0=None):
    """THE LINE'S FIRST CANDLE OF A SIZE (2026-10-29: a chart would not scroll back past a circle's birth): the start (epoch ms)
    of the first candle of `size` with a level - the line's own first candle, by the one rule its candles are laid by (columns from the
    history's start), the same whatever stretch a chart shows. A line has its past before its birth, so its first candle is never the
    birth. Kept per averaging, size and parts by what its members read (members_read), never the world's version. None when the line has no candle of that size.
    WITHOUT A SECOND PASS (the same evening: a sector's reply computed its line twice): `rows` and `t0` are the caller's own reply and
    the start it asked from - a reply that began at or before the history's start already holds the first candle; otherwise the rule
    is run over a stretch from the history's start that doubles until a candle appears (cheap where the data begins early)."""
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    r = sel.check(recipe)
    P = path(r, avg, XT.reach(cal, now, r["res"]), parts)
    key = (P.M.read_id, check_avg(avg), size, tuple(parts))             # what its members read, never the world's version
    hit = _FIRSTS.get(key, _MISS)
    if hit is not _MISS:
        return hit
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
    size from them, as a security's), worked out for the trading days asked (candles.LineRecord)."""
    r = sel.check(recipe)
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    P = path(r, avg, XT.reach(cal, now, r["res"]), _c.SESSION)
    held = np.flatnonzero(~np.isnan(P.L))
    first_start = int(P.starts[held[0]]) if len(held) else None                                  # the first candle with a level
    first_inside = int(P.starts[held[0] + 1]) if len(held) and held[0] + 1 < len(P.starts) else None   # the first candle the inside rule can price: it reads the level before it
    make = lambda size: (lambda t0, t1: columns(r, avg, size, t0, t1, _c.SESSION))
    return [_c.LineRecord(r["res"], make(r["res"]), cal, first_start), _c.LineRecord(_c.FINEST, make(_c.FINEST), cal, first_inside)]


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
                cube[i, j, _world.FIELDS.index("vw")] = c                 # a candle that traded has its VWAP: one share at its close
    return _world.Matrix("rig", 0.0, size, tuple(parts), int(a), int(b), list(names), starts, ends, _world.FIELDS, cube, None, 0,
                         np.ones((len(names), len(starts)), dtype=bool), np.arange(len(starts)), False)


def _rig_line_key(chk, R, px, rows15, q15, S, cal, day):
    """R6 OVER A GROUP'S LINE (kept's rig, its records as the engine reads them: records): the line's key (kept.line_id) held against its
    built candles (kept._rig_built_id) at the recipe's size and at a finer one, at a session's close and at the start of a trading day.
    SAFETY: whatever moves the built candles before the cut - a member's close, a member's open, a member's finer candle inside a past day -
    moves the key. STABILITY: a member's candle after the cut moves neither. The rig's px and rows15 moved in place and put back."""
    import copy
    import kept as KP
    import timeline as TL
    fine = XT.size_named(15, "minute")
    src = lambda: TL.TapeSource.of_records({"L": records(R, "rebal")})
    was = (copy.deepcopy(px), copy.deepcopy(rows15))

    def put(nm, k, v):
        px[nm][k] = v

    def put15(nm, q, v):
        rows15[nm][q] = v
    before = [("a member's close of an earlier day", lambda: put("A", 1, (16, 21))), ("a member's open of an earlier day", lambda: put("A", 3, (11, 12))),
              ("a member's open of the day of the finer candles", lambda: put("B", 2, (52, 50))),
              ("a member's finer close inside a past day", lambda: put15("A", q15[1], (21.0, 23.0))), ("a member's finer open inside a past day", lambda: put15("B", q15[2], (49.0, 46.0)))]
    after = [("a member's close of a later day", lambda: put("A", 5, (12, 16)))]
    said, bad = [], []
    try:
        for z in (day, fine):
            for where, at in (("at a session's close", int(XT.parts_at(cal, S[4])[2])), ("at the start of a trading day", int(S[4]))):
                b0, i0 = KP._rig_built_id(src(), "L", z, at), KP.line_id(src(), "L", z, at)
                for side, muts in (("before", before), ("after", after)):
                    for what, mut in muts:
                        mut()
                        b_, i_ = KP._rig_built_id(src(), "L", z, at) != b0, KP.line_id(src(), "L", z, at) != i0
                        px.clear(); px.update(copy.deepcopy(was[0])); rows15.clear(); rows15.update(copy.deepcopy(was[1]))
                        said.append((side, z, where, what, b_, i_))
                        if (side == "before" and b_ and not i_) or (side == "after" and (b_ or i_)):
                            bad.append((side, z, where, what, b_, i_))
    finally:
        px.clear(); px.update(was[0]); rows15.clear(); rows15.update(was[1])
    moved = sum(1 for s_, *_x, b_, _i in said if s_ == "before" and b_)
    chk("R6 OVER A GROUP'S LINE (%d mutations, %d moved its built candles before the cut; at the recipe's size and at 15 minutes, at a session's close and at the start of a trading day): never the candles moved and the key not; nothing after the cut moves either"
        % (len(said), moved), not bad and moved >= 8, bad)


def _selftest():
    PRESET ="close~/~othersgeo"                                 # each member ÷ the others, as the saved line holds it: each(close~/~othersgeo)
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
    fake_ds = {"matrix": {"starts": np.array(S, dtype=np.int64), "ends": np.array([e for _s, e in D], dtype=np.int64), "cut": False}, "mtime": 1.0}
    _pre, open15, close15, _post = XT.parts_at(cal, S[2])          # 01-06's session: A trades in its 2nd and 4th quarter-hours, B in its 3rd, C never
    q15 = [s for s, _e in XT.slots(cal, open15, close15, "15m", _c.SESSION)]
    rows15 = {"A": {q15[1]: (21.0, 22.0), q15[3]: (18.0, 18.0)}, "B": {q15[2]: (48.0, 46.0)}, "C": {}}
    try:
        _world.matrix = lambda ds, kind, floor, size, a, b, parts, ids=None, flow=False: _rig_matrix(["A", "B", "C"] if ids is None else list(ids), size, a, b, parts, (lambda nm: rows15.get(nm, {})) if XT.nests(cal, size, day) and size != day else (lambda nm: fold(nm, size)))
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
        # THE SEAM OF A PLACE (one definition, group_facts.place_among): a name's chart reads its group moment by moment (the innermost circle
        # holding it, with every name that circle holds), a group's chart one group through time (here A B C, chosen at a moment). A hand tree:
        # through 01-06 one circle holds A B C; from 01-07 A sits in a circle with X and with a circle inside it holding B and C. Where the
        # charted group IS the name's group at a candle the two places are equal; where not they differ, and each says which group it read.
        import groups as _gp
        import group_facts as _gf
        import facts as _fx
        import world as _wd
        seam_ids = ["A", "B", "C", "X"]
        Cs = np.array([[np.nan if px[t][k_] is None else px[t][k_][1] for k_ in range(6)] for t in ("A", "B", "C")] + [[100.0] * 6])
        _gp.MATRIX = _fx.MATRIX = _wd.hand(seam_ids, np.array(S, dtype=np.int64), np.array([e for _s, e in D], dtype=np.int64),
                                           {"o": Cs, "c": Cs, "v": np.where(np.isnan(Cs), np.nan, 1e6), "vw": Cs.copy()}, np.ones(Cs.shape, dtype=bool))
        _gp.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({"A": "r.0", "B": "r.0", "C": "r.0"} if end_ns <= int(D[2][1]) else {"A": "r.0", "X": "r.0", "B": "r.0.0", "C": "r.0.0"})
        dq._load = lambda: dict(fake_ds, by_t={})
        try:
            _gp._TABLES.clear(); _gf._TABLES.clear(); _fx._TABLES.clear()
            gS = {"g": "cluster", "set": "sp500", "window": 2, "res": day}
            Gs = _gp.table(gS, day)
            name_side = _gf.table("rank" + _gp.tag(gS) + "(dollars)", day)["vals"]
            dq._load = lambda: fake_ds
            grp_side = each(R, "rebal", day, "rank(dollars)", None, b_end)
            ends_g = columns(R, "rebal", day, None, b_end, _c.SESSION)["end"].tolist()
            at_slot = [list(Gs["ends"]).index(e_) for e_ in ends_g]
            agree, differ, said = 0, 0, []
            for t in ("A", "B", "C"):
                row_g = grp_side["m"][grp_side["members"].index(t)]
                for c_, j_ in enumerate(at_slot):
                    own_group = sorted(_gp.members_at(Gs, t, j_))
                    a_, b_ = name_side[Gs["row"][t], j_], row_g[c_]
                    if a_ != a_ and b_ is None:
                        continue
                    if own_group == ["A", "B", "C"]:
                        agree += int(b_ is not None and a_ == b_)
                        differ += int(not (b_ is not None and a_ == b_))
                    elif b_ is not None and a_ == a_ and a_ != b_:
                        said.append("%s at the candle ending %s: its chart read %s (%d), the group's A B C (%d)" % (t, XT.wall(int(ends_g[c_])), " ".join(own_group), a_, b_))
            chk("THE SEAM OF A PLACE: where the charted group (A B C) is the name's own group at a candle, its place on its own chart equals its line in the group's each (%d candles, none apart); where not, they differ and say which group each read (%s)" % (agree, "; ".join(said[:3])),
                agree >= 8 and differ == 0 and len(said) >= 3, (agree, differ, said))
        finally:
            _gp.MATRIX = _fx.MATRIX = None
            _gp.TREE = None
            _gp._TABLES.clear(); _gf._TABLES.clear(); _fx._TABLES.clear()
            dq._load = lambda: fake_ds
        # A MEMBER'S LINE KEPT BY THE CANDLES IT READ: the engine's members' lines at the rig's finer size on a group whose recipe is of
        # trading days, a member's finer candle moved between two asks (its trading days unmoved, so the recipe's set reads the same) - the
        # second ask is the moved candle's, never the one kept before it
        import engine_chart as _ec
        grp_e, fine_e = {"recipe": R, "avg": "rebal"}, XT.size_named(15, "minute")
        try:
            _ec._EACHES.clear()
            e_before = _ec._member_each(grp_e, "close", fine_e, "top")
            id_set = read_id(R)
            rows15["A"][q15[3]] = (18.0, 27.0)                          # A's fourth finer candle of 01-06 laid again: its close 18 -> 27
            e_after = _ec._member_each(grp_e, "close", fine_e, "top")
            fresh = each(R, "rebal", fine_e, "close")
            at_a = lambda E_: E_["m"][E_["members"].index("A")][E_["start"].index(q15[3])]
            chk("A MEMBER'S LINE KEPT BY THE CANDLES IT READ: a member's finer candle moved under a group of trading days (the recipe's set unmoved: %s), the engine's kept line answers the moved candle (A's close %s, then %s), as a fresh each does"
                % (read_id(R) == id_set, at_a(e_before), at_a(e_after)),
                read_id(R) == id_set and at_a(e_before) == 18.0 and at_a(e_after) == 27.0 and e_after["m"] == fresh["m"], (at_a(e_before), at_a(e_after)))
        finally:
            rows15["A"][q15[3]] = (18.0, 18.0)
            _ec._EACHES.clear()
        # THE MEMBERS ARE KEPT BY WHAT THEY READ, NEVER THE WORLD'S VERSION: the members, their line, their geometric average and the line's
        # first candle asked; the world's version moved with no cell moved - nothing made again; a member's candle moved - made again
        memos_m = (_MEMBERS, _PATHS, _GEO, _FIRSTS)
        def ask_all():
            """The four asked; -> how many makings the memos hold (each making kept under its own key)."""
            members_of(R, b_end, _c.SESSION)
            path(R, "rebal", b_end, _c.SESSION)
            geo_kept(R)
            first_moment(R, "rebal", day)
            return sum(len(m_) for m_ in memos_m)
        was_a = px["A"][4]
        try:
            for m_ in memos_m:
                m_.clear()
            first_made = ask_all()
            fake_ds["mtime"] = 2.0                                        # the world laid again: its version moved, no cell moved
            after_version = ask_all() - first_made
            px["A"][4] = (12, 13)                                         # A's 01-08 close laid again: 12 -> 13
            after_cell = ask_all() - first_made - after_version
            chk("THE MEMBERS ARE KEPT BY WHAT THEY READ, NEVER THE WORLD'S VERSION: the members, their line, their geometric average and the line's first candle made once (%d makings); the world's version moved with no cell moved: %d made again; a member's candle moved: %d made again"
                % (first_made, after_version, after_cell), first_made >= 4 and after_version == 0 and after_cell >= 4, (first_made, after_version, after_cell))
        finally:
            px["A"][4] = was_a
            fake_ds["mtime"] = 1.0
            for m_ in memos_m:
                m_.clear()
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
        chk("A PATH IS KEPT BY WHAT IT READ (2026-11-02): asked again with the same market reply, the same path (a 257-name lineage's had been built for every ask - 144 times in a run); with the next reply and no candle it reads moved, the same path - a reply that moved a candle moves its cells' identity (the members' rig above)",
            over1 is over2 and over3 is over1)
        recs = records(R, "rebal")
        chk("the engine's records: one at the recipe's size, one at the finest; the first's candles equal the columns", [r_.size for r_ in recs] == [day, _c.FINEST]
            and recs[0].read(cal.index("2025-01-02"), cal.index("2025-01-10"))["c"].tolist() == got)
        chk("the record at the recipe's size begins at the first candle with a level (01-02); the finest begins at the candle after it (01-03) - the inside rule reads the level before its candle, so a run at a finer size starts there and never asks a day the line cannot price",
            recs[0].first() == cal.index("2025-01-02") and recs[1].first() == cal.index("2025-01-03") and recs[1].held(cal.index("2025-01-02"), cal.index("2025-01-02"), _c.NEVER) == set(), (recs[0].first(), recs[1].first()))
        _rig_line_key(chk, R, px, rows15, q15, S, cal, day)
        # EACH MEMBER ÷ THE OTHERS (the preset): each member's own close over the geometric average of the others' growth, by hand
        flat = [(10, 10)] * 6
        px.update({"M": flat, "X": [(10, 10), (20, 20), (10, 10), (10, 10), (10, 10), (10, 10)], "Y": flat, "W": [(10, 10), (10, 20), (20, 20), (20, 20), (20, 20), (20, 20)],
                   "Z": [(10, 10), (12, 12), (9, 9), (15, 15), (15, 15), (18, 18)]})
        line = lambda o, i: [None if v is None else v for v in o["m"][i]]
        sel.members = lambda r: {"o3": ["M", "X", "Y"], "o2": ["M", "W", "Y"], "mir": ["X", "Z", "W"], "pair": ["X", "Z"], "holes": ["A", "B", "C"]}[r["name"]]
        o3 = each(dict(R, name="o3"), "rebal", day, PRESET, None, b_end)
        o2 = each(dict(R, name="o2"), "rebal", day, PRESET, None, b_end)
        lm3, lm2 = line(o3, o3["members"].index("M")), line(o2, o2["members"].index("M"))
        avg3 = [10.0 / v for v in lm3]                                # M is 10 throughout: the others' average is 10 over its line
        chk("THE OTHERS' AVERAGE IS GEOMETRIC: two others, one x2 then x0.5 and one flat, end where they began - 0 % - and stand at +41.42 % while one is at +100 % and the other at 0 %",
            abs(avg3[5] / avg3[0] - 1) < 1e-12 and abs(avg3[1] / avg3[0] - 2 ** 0.5) < 1e-12 and abs(10.0 / lm2[5] / (10.0 / lm2[0]) - 2 ** 0.5) < 1e-12, (avg3, lm2))
        wk = XT.size_named(1, "week")
        o3w = each(dict(R, name="o3"), "rebal", wk, PRESET, None, b_end)
        cw = columns(dict(R, name="o3"), "rebal", wk, None, b_end, _c.SESSION)
        cd = columns(dict(R, name="o3"), "rebal", day, None, b_end, _c.SESSION)
        shared = [(int(e), k) for k, e in enumerate(cw["end"].tolist()) if int(e) in cd["end"].tolist()]
        iw, idd = o3w["members"].index("M"), o3["members"].index("M")
        chk("...TWO SIZES AGREE AT EVERY SHARED END: the preset asked at the week and at the day reads the same at each end both hold - whatever candles the chart holds",
            len(shared) >= 1 and all(abs(o3w["m"][iw][k] - o3["m"][idd][cd["end"].tolist().index(e)]) < 1e-12 for e, k in shared), (shared, o3w["m"][iw], o3["m"][idd]))
        om = each(dict(R, name="mir"), "rebal", day, PRESET, None, b_end)
        logs = np.log(np.array([[np.nan if v is None else v for v in r_] for r_ in om["m"]]))
        sums = np.nansum(np.diff(logs, axis=1), axis=0)
        chk("...THE MIRROR AT EVERY COUNT: at every step with the membership whole, the log changes of all three members' lines sum to zero", np.allclose(sums, 0.0, atol=1e-12), sums.tolist())
        op = each(dict(R, name="pair"), "rebal", day, PRESET, None, b_end)
        rx = [a_ / (c_[1] / 1.0) for a_, c_ in zip(op["m"][op["members"].index("X")], px["Z"])]
        xz = [x_[1] / z_[1] for x_, z_ in zip(px["X"], px["Z"])]
        chk("...THE PAIR: with one other member the average is that member - each line is the member over the other name's close, up to a constant",
            np.allclose(np.array(op["m"][op["members"].index("X")]) / np.array(xz), op["m"][op["members"].index("X")][0] / xz[0], rtol=1e-12), (op["m"], xz))
        oh = each(dict(R, name="holes"), "rebal", day, PRESET, None, b_end)

        def by_hand(m_):                                              # the others of m by hand, step by step: at each candle the mean log change of the others that have it, each since its own last close; one with no candle there is not counted (unknown is not zero) - 100 at the birth (01-03)
            acc = [0.0]
            for k_ in range(1, 6):
                ds_ = []
                for o_ in ("A", "B", "C"):
                    seen = [v[1] for v in px[o_][:k_] if v is not None]
                    if o_ != m_ and px[o_][k_] is not None and seen:
                        ds_.append(np.log(px[o_][k_][1] / seen[-1]))   # its whole change since its last close
                acc.append(acc[-1] + (float(np.mean(ds_)) if ds_ else 0.0))
            return [None if px[m_][k_] is None else px[m_][k_][1] / (100.0 * float(np.exp(acc[k_] - acc[1]))) for k_ in range(6)]
        hand = {m_: by_hand(m_) for m_ in ("A", "B", "C")}
        same = all(((a_ is None) == (b_ is None)) and (a_ is None or abs(a_ - b_) < 1e-9) for m_ in ("A", "B", "C") for a_, b_ in zip(oh["m"][oh["members"].index(m_)], hand[m_]))
        chk("...THE SEAM, ON NAMES WITH HOLES: every member's line is its own close over the others' average made by hand over the members less it - C with no candle on 01-07 has no point there and enters no step of A's and B's others there - unknown is not zero - and at 01-08 its whole change since its last close enters once",
            same, (oh["m"], hand))
        # A LINE THAT REACHES BACK, ON NAMES WITH HOLES: the SMA 2 of each member ÷ the others asked from 01-07, each value the mean of that
        # member's own last two candles' values by hand - C, with no candle on 01-07, steps nothing there, so at 01-08 its two are 01-06 and 01-08
        def hand_sma2_h(m_, k_):
            own_k = [q_ for q_ in range(6) if px[m_][q_] is not None]
            if k_ not in own_k or own_k.index(k_) < 1:
                return None
            w_ = [hand[m_][q_] for q_ in own_k[own_k.index(k_) - 1:own_k.index(k_) + 1] if hand[m_][q_] is not None]
            return sum(w_) / len(w_) if w_ else None
        sh = each(dict(R, name="holes"), "rebal", day, "sma:2(close~/~othersgeo)", S[3], b_end)
        sh_ok = [(m_, k_ + 3, a_, hand_sma2_h(m_, k_ + 3)) for i_, m_ in enumerate(sh["members"]) for k_, a_ in enumerate(sh["m"][i_])]
        chk("A LINE THAT REACHES BACK, ON NAMES WITH HOLES: the SMA 2 of each member ÷ the others from 01-07, each the mean of that member's own last two candles' values by hand, its warm-up its own candle before the view, nothing stepped where it has no candle",
            len(sh_ok) == 9 and all(((a_ is None) == (b_ is None)) and (a_ is None or abs(a_ - b_) <= 1e-12 * abs(b_)) for _m, _k, a_, b_ in sh_ok) and sum(1 for x_ in sh_ok if x_[2] is not None) >= 5, sh_ok)
        hcol = columns(dict(R, name="holes"), "rebal", day, None, b_end, _c.SESSION)
        hc = hcol["end"].tolist()
        theirs = {m_: {"end": hcol["end"], "c": geo_line({"kind": "others", "of": dict(R, name="holes"), "member": m_}, day, hcol["start"], hcol["end"])} for m_ in ("A", "B", "C")}
        line_of = {m_: dict(zip(c_["end"].tolist(), c_["c"].tolist())) for m_, c_ in theirs.items()}
        seam = []
        for i_, m_ in enumerate(oh["members"]):
            for k_, e_ in enumerate(hc):
                own, g_ = px[m_][k_], line_of[m_].get(e_)
                want = None if own is None or g_ is None or g_ != g_ else own[1] / g_
                got_ = oh["m"][i_][k_]
                seam.append((got_ is None) == (want is None) and (got_ is None or abs(got_ - want) <= 1e-12 * abs(want)))
        chk("...THE SEAM AGAINST GROUP_LINE'S OWN LINE: every member's line is two_lines(its own close, the line group_line makes of the recipe {kind: others, of: the group, member}) point for point - the one sum less a row against the group less that member summed alone - holes included",
            len(seam) == 18 and all(seam), (oh["m"], {m_: c_["c"].tolist() for m_, c_ in theirs.items()}))
        refused = None
        try:
            columns({"kind": "others", "of": dict(R, name="holes"), "member": "A"}, "rebal", day, None, b_end, _c.SESSION)
        except ValueError as ex_:
            refused = str(ex_)
        chk("...a group's others are read by their geometric average alone: a line of them by an averaging is refused in words", refused is not None and "geometric" in refused, refused)
        geo_refused = None
        try:
            columns(dict(R, name="holes"), "geo", day, None, b_end, _c.SESSION)
        except ValueError as ex_:
            geo_refused = str(ex_)
        chk("THE AVERAGINGS ARE THE THREE HOLDINGS: the geometric average is a measure no holding follows - no line is asked by it",
            AVGS == ("rebal", "members", "hold") and geo_refused is not None, geo_refused)
        Rh = dict(R, name="holes")
        bh = XT.reach(cal, XT.now_ns(), day)
        chk("THE MEMBERS ARE KEPT ONCE: every holding of the group and its geometric average read the one Members (members_of keys no averaging), and a member's others are a view of it",
            path(Rh, "rebal", bh, _c.SESSION).M is path(Rh, "hold", bh, _c.SESSION).M is geo_kept(Rh)[0] is members_of(Rh, bh, _c.SESSION)
            and members_of({"kind": "others", "of": Rh, "member": "A"}, bh, _c.SESSION)._M is members_of(Rh, bh, _c.SESSION))
        # WHAT HAS NO INFORMATION ENTERS NO CALCULATION: G has no candle on 01-06 and 01-07 (a gap of two), D none after 01-06 (it left).
        # Over G's gap the equal-change average and each member's others are those of A and B alone; at 01-08 G's whole change since its
        # last close (6 -> 9) enters once; G has no point where it has no candle; read at the week, the line is the day's at every end
        # both hold. THE HELD LINE KEEPS WHAT A LEFT MEMBER WAS WORTH: held, D stands at its last close (9) from 01-06 on.
        px.update({"G": [(5, 5), (5, 6), None, None, (8, 9), (9, 9)], "D": [(7, 7), (7, 8), (8, 9), None, None, None]})
        sel.members = lambda r: {"gap": ["A", "B", "G"], "left": ["A", "B", "D"], "two": ["A", "B"]}[r["name"]]
        Rg, Rd, R2 = dict(R, name="gap"), dict(R, name="left"), dict(R, name="two")
        lg, l2 = columns(Rg, "rebal", day, None, b_end, _c.SESSION)["c"], columns(R2, "rebal", day, None, b_end, _c.SESSION)["c"]
        og, o2 = each(Rg, "rebal", day, PRESET, None, b_end), each(R2, "rebal", day, PRESET, None, b_end)
        cl = lambda nm, k_: px[nm][k_][1] if px[nm][k_] is not None else None
        step = lambda xs, k_: xs[k_] / xs[k_ - 1]
        mean_r = lambda k_, last_: float(np.mean([cl("A", k_) / cl("A", k_ - 1), cl("B", k_) / cl("B", k_ - 1), cl("G", k_) / last_]))
        over_gap = all(abs(step(lg, k_) - step(l2, k_)) < 1e-12 for k_ in (2, 3))
        back = abs(step(lg, 4) - mean_r(4, 6.0)) < 1e-12 and abs(step(lg, 5) - mean_r(5, 9.0)) < 1e-12
        va, va2 = og["m"][og["members"].index("A")], o2["m"][o2["members"].index("A")]
        oth_gap = all(abs(va[k_] / va[k_ - 1] - va2[k_] / va2[k_ - 1]) < 1e-12 for k_ in (2, 3))
        dB, dG = np.log(cl("B", 4) / cl("B", 3)), np.log(9.0 / 6.0)          # A's others at G's return: B's change and G's whole change since its last close
        oth_back = abs((va[4] / va[3]) - (cl("A", 4) / cl("A", 3)) / float(np.exp((dB + dG) / 2))) < 1e-12
        g_none = [v_ is None for v_ in og["m"][og["members"].index("G")]] == [False, False, True, True, False, False]
        wk_ = XT.size_named(1, "week")
        cw = columns(Rg, "rebal", wk_, None, b_end, _c.SESSION)
        cd = columns(Rg, "rebal", day, None, b_end, _c.SESSION)
        shared = [(int(e_), float(c_)) for e_, c_ in zip(cw["end"], cw["c"]) if int(e_) in set(int(x_) for x_ in cd["end"])]
        by_day = dict(zip((int(x_) for x_ in cd["end"]), (float(x_) for x_ in cd["c"])))
        two_sizes = len(shared) >= 2 and all(abs(c_ - by_day[e_]) < 1e-9 for e_, c_ in shared)
        chk("WHAT HAS NO INFORMATION ENTERS NO CALCULATION: over G's gap of two candles the equal-change average and A's others step exactly as A and B's alone; at its return its whole change since its last close (6 -> 9) enters once; "
            "G has no point where it has no candle; read at the week, the line is the day's at every end both hold",
            over_gap and back and oth_gap and oth_back and g_none and two_sizes, (over_gap, back, oth_gap, oth_back, g_none, shared))
        hd = columns(Rd, "hold", day, None, b_end, _c.SESSION)["c"]
        last_d = lambda k_: cl("D", min(k_, 2))
        held_hand = [100.0 * float(np.mean([cl("A", k_) / cl("A", 1), cl("B", k_) / cl("B", 1), last_d(k_) / cl("D", 1)])) for k_ in range(1, 6)]
        ld = columns(Rd, "rebal", day, None, b_end, _c.SESSION)["c"]
        od = each(Rd, "rebal", day, PRESET, None, b_end)
        vd = od["m"][od["members"].index("A")]
        after = all(abs(step(ld, k_) - step(l2, k_)) < 1e-12 and abs(vd[k_] / vd[k_ - 1] - va2[k_] / va2[k_ - 1]) < 1e-12 for k_ in (3, 4, 5))
        chk("THE HELD LINE KEEPS WHAT A LEFT MEMBER WAS WORTH; AN AVERAGE OF CHANGES COUNTS ONLY WHO IS IN THE GROUP WITH A CANDLE: D's last candle is 01-06 - held, the line runs through it with D standing at its last close; "
            "from 01-07 on the equal-change average and A's others step as A and B's alone",
            np.allclose(np.asarray(hd[1:], dtype=float), held_hand, rtol=0, atol=1e-9) and after, (list(hd), held_hand, after))
        # LISTED MEANS COUNTED AT SOME CANDLE OF THE STRETCH ASKED: D's last candle is 01-06 - asked from 01-06 both layers list it, its
        # value there and none after; asked from 01-07 neither does
        lay = lambda t0_: (member_lines(Rd, "rebal", day, t0_, b_end), each(Rd, "rebal", day, PRESET, t0_, b_end))
        (m6, o6), (m7, o7) = lay(S[2]), lay(S[3])
        d6 = lambda L_: L_["m"][L_["members"].index("D")]
        chk("LISTED MEANS COUNTED AT SOME CANDLE OF THE STRETCH ASKED: D, whose last candle is 01-06, is listed by both layers asked from 01-06 - a value there, none after - and by neither asked from 01-07",
            m6["members"] == o6["members"] == ["A", "B", "D"] and all(d6(L_)[0] is not None and all(v_ is None for v_ in d6(L_)[1:]) for L_ in (m6, o6))
            and m7["members"] == o7["members"] == ["A", "B"], (m6["members"], o6["members"], m7["members"], o7["members"], d6(m6), d6(o6)))
        sel.members = lambda r: {"one": ["A"], "o3": ["M", "X", "Y"]}[r["name"]]
        chk("THE MENU'S WORD IS A FACT OF THE RECIPE: a group whose members never stand beside one another has no others, said in words; one that has them, none",
            others_word(dict(R, name="one")) is not None and "no others" in others_word(dict(R, name="one")) and others_word(dict(R, name="o3")) is None)
        # EACH MEMBER ÷ THE OTHERS OVER A LINEAGE WHOSE MEMBERS CHANGE: born at 01-03's close as E F G; re-formed at 01-07's close as E F H (G leaves,
        # H joins, in force from 01-08, the candle that begins there); F's first price is 01-03 (mid-history, a member already), H's 01-06
        # (before it joins). G trades on after it leaves and H before it joins: neither line has a point there - a member's line is drawn
        # where it is a member.
        import lineage as _ln
        ln_was = (_ln.TREES, _ln.BIRTHS, _ln.MATRIX, _ln.TABLE_DIR, _ln.VERSION)
        px.update({"E": [(10, 10), (12, 12), (9, 9), (15, 15), (15, 15), (18, 18)], "F": [None, (20, 20), (22, 22), (20, 20), (25, 25), (25, 25)],
                   "G": [(30, 30), (30, 30), (33, 33), (30, 30), (36, 36), (30, 30)], "H": [None, None, (5, 5), (6, 6), (4, 4), (5, 5)]})
        _pre, open8, close8, _post = XT.parts_at(cal, S[4])          # 01-08's session: inside the candle of the recipe's size under way after the re-forming
        quarter = XT.size_named(15, "minute")                   # the finer size the lineage's candle under way is read at
        q8 = [s for s, _e in XT.slots(cal, open8, close8, quarter, _c.SESSION)]
        rows15.update({"E": {q8[1]: (16.0, 16.0), q8[3]: (15.0, 15.0)}, "F": {q8[2]: (24.0, 24.0), q8[5]: (25.0, 25.0)}, "G": {q8[2]: (35.0, 35.0), q8[6]: (36.0, 36.0)},
                       "H": {q8[1]: (5.0, 5.0), q8[4]: (4.0, 4.0)}})
        bs_l = [int(D[1][1]), int(D[3][1])]
        tree = lambda key, *mss: {"key": key, "inside": [t_ for ms in mss for t_ in ms], "root": {"id": "r", "atoms": [], "children": [{"id": "r.%d" % c_, "atoms": list(ms), "children": [], "topdv": ms[0]} for c_, ms in enumerate(mss)]}}
        trees_l = {bs_l[0]: tree("k1", ["E", "F", "G"]), bs_l[1]: tree("k2", ["E", "F", "H"], ["G", "J"])}   # after the re-forming G is held by a cluster of its own with J; before it, no cluster holds H
        try:
            _ln.TREES, _ln.BIRTHS, _ln.MATRIX, _ln.TABLE_DIR, _ln.VERSION = (lambda birth: trees_l.get(int(birth))), bs_l, None, None, None
            _ln._TABLES.clear()
            sel.members = real[3]
            gL = {"g": "cluster", "set": "sp500", "window": "all", "res": day, "cadence": "1W"}
            TL_ = _ln.table(gL)
            lidL = [lid_ for lid_, x_ in TL_["periods"][0].items() if x_["members"] == ["E", "F", "G"]][0]
            rL = {"kind": "lineage", "set": "sp500", "window": "all", "res": day, "cadence": "1W", "id": lidL, "as_of": D[5][1] // 1_000_000}
            mem_at = lambda k_: ["E", "F", "G"] if k_ <= 3 else ["E", "F", "H"]   # the period in force over each candle: the first from its past through 01-07, the second from 01-08 (it begins at the re-forming)

            def lv(nm, k_):                                           # a member's log level at the end of candle k: its last close by then (none before its first)
                seen_ = [v_[1] for v_ in px[nm][:k_ + 1] if v_ is not None]
                return float(np.log(seen_[-1])) if seen_ else None

            def acc_less(m_):                                         # the others' accumulated log average at each end, by hand: the mean change over the others in force with a level before it
                acc_, out_ = 0.0, []
                for k_ in range(6):
                    if k_ > 0:
                        ch_ = [lv(o_, k_) - lv(o_, k_ - 1) for o_ in mem_at(k_) if o_ != m_ and lv(o_, k_ - 1) is not None]
                        acc_ += sum(ch_) / len(ch_) if ch_ else 0.0
                    out_.append(acc_)
                return out_
            AL = {m_: acc_less(m_) for m_ in ("E", "F", "G", "H")}

            def hand_day(m_):                                         # its own close over the others' line, 100 at the birth (01-03), in force or not (ONE DEFINITION: a name is never among its own others); none where it has no candle or no others
                return [None if (px[m_][k_] is None or not any(lv(o_, k_) is not None for o_ in mem_at(k_) if o_ != m_))
                        else px[m_][k_][1] / (100.0 * float(np.exp(AL[m_][k_] - AL[m_][1]))) for k_ in range(6)]

            def was_day(m_):                                          # the line as it was drawn before: where the name is in force alone
                return [v_ if m_ in mem_at(k_) else None for k_, v_ in enumerate(hand_day(m_))]
            oL = each(rL, "rebal", day, PRESET, None, b_end)
            rkL, plL = each(rL, "rebal", day, "rank(dollars)", None, b_end), each(rL, "rebal", day, "placed(close)", None, b_end)
            rk_ = {m_: rkL["m"][rkL["members"].index(m_)] for m_ in rkL["members"]}
            pl_ = {m_: plL["m"][plL["members"].index(m_)] for m_ in plL["members"]}
            chk("A PLACE INSIDE EACH OVER A LINEAGE IS AMONG THE MEMBERS CHOSEN AT THE CANDLE'S CLOSE: 01-06 among E F G (G 33 1st, F 22 2nd, E 9 3rd; H none), 01-07 - the re-forming close - among E F H (F 20 1st, E 15 2nd, H 6 3rd; G none), three placed at each",
                [rk_[m_][2] for m_ in ("E", "F", "G", "H")] == [3, 2, 1, None] and [rk_[m_][3] for m_ in ("E", "F", "G", "H")] == [2, 1, None, 3]
                and [pl_[m_][3] for m_ in ("E", "F", "H")] == [3, 3, 3] and pl_["G"][3] is None, (rk_, pl_))
            import rules as _rl_s
            said_s, want_s = {}, {}
            for L_, by_ in (("rank(close)", "close"), ("rank(" + PRESET + ")", PRESET), ("rank(sma:12(" + PRESET + "))", "sma:12(" + PRESET + ")"), ("sma:3(rank(" + PRESET + "))", PRESET)):
                want_s[L_] = _rl_s.rank_refusal(by_)
                try:
                    each(rL, "rebal", day, L_, None, b_end)
                    said_s[L_] = None
                except ValueError as ex_:
                    said_s[L_] = str(ex_)
            chk("A RANK READS WHAT HAS NO SCALE, REFUSED WHERE A MEMBER'S PLACE IS MADE in the one owner's words: by the close, by each member ÷ the others, by an SMA 12 of it, inside a machine over the place",
                all(said_s[L_] is not None and said_s[L_] == want_s[L_] for L_ in said_s), (said_s, want_s))
            dlL = each(rL, "rebal", day, "dollars", None, b_end)
            dv_ = {m_: dlL["m"][dlL["members"].index(m_)] for m_ in dlL["members"]}
            hiL, loL = each(rL, "rebal", day, "highest(dollars)", None, b_end), each(rL, "rebal", day, "lowest(dollars)", None, b_end)
            def among_hand(k_, pick_):                                  # by hand: among the members the group holds at the close of candle k_ that have a value there
                got_ = [dv_[m_][k_] for m_ in (("E", "F", "G") if k_ <= 2 else ("E", "F", "H")) if m_ in dv_ and dv_[m_][k_] is not None]   # the group on view at the close: the re-forming close (candle 3) already holds the new members
                return pick_(got_) if got_ else None
            hand_hi, hand_lo = [among_hand(k_, max) for k_ in range(6)], [among_hand(k_, min) for k_ in range(6)]
            same_hi = lambda lay_, hand_: lay_["members"] and all(lay_["m"][i_] == hand_ for i_ in range(len(lay_["members"])))
            chk("THE HIGHEST AND THE LOWEST AMONG THE MEMBERS INSIDE EACH OVER A LINEAGE, BY HAND from the members' own values among those the group holds at the candle's close: at 01-06 among E F G (33 and 9), at 01-07 - the re-forming close - among E F H (20 and 6, G's own value left out), one fact served for every member, unknown where none has a value",
                same_hi(hiL, hand_hi) and same_hi(loL, hand_lo) and abs(hand_hi[2] - 33e-6) < 1e-12 and abs(hand_lo[2] - 9e-6) < 1e-12 and abs(hand_hi[3] - 20e-6) < 1e-12 and abs(hand_lo[3] - 6e-6) < 1e-12
                and dv_["G"][3] is not None and dv_["G"][3] > hand_hi[3], (hiL["m"], hand_hi, loL["m"], hand_lo, dv_))
            ends_L =columns(rL, "rebal", day, None, b_end, _c.SESSION)["end"].tolist()
            same_ = lambda a_, b_: (a_ is None) == (b_ is None) and (a_ is None or abs(a_ - b_) <= 1e-12 * abs(b_))
            chk("EACH MEMBER ÷ THE OTHERS OVER A LINEAGE WHOSE MEMBERS CHANGE, by hand at the recipe's ends: G leaves at the re-forming and H joins, F's first price comes after the first candle, H's before it joins - every name's line its own close over the mean log growth of the others in force with a level, 100 at the birth - in force or not",
                ends_L == [int(e_) for _s, e_ in D] and oL["members"] == ["E", "F", "G", "H"] and all(same_(a_, b_) for m_ in oL["members"] for a_, b_ in zip(oL["m"][oL["members"].index(m_)], hand_day(m_))),
                (oL["m"], {m_: hand_day(m_) for m_ in oL["members"]}))
            gm, hm_ = oL["m"][oL["members"].index("G")], oL["m"][oL["members"].index("H")]
            chk("...A NAME'S LINE RUNS AT EVERY CANDLE IT HAS ONE, in force or not: G, trading after it left, has its points from 01-08 (over E F H); H, trading before it joined, its points from its first price (over E F G); F none before its first price",
                gm[4] is not None and gm[5] is not None and gm[3] is not None and hm_[2] is not None and hm_[3] is not None and hm_[4] is not None and oL["m"][1][0] is None and oL["m"][1][1] is not None, (gm, hm_))
            want_in = lambda m_, vals_: [None if v_ is None else (1 if m_ in mem_at(k_) else 0) for k_, v_ in enumerate(vals_)]
            ml_L = member_lines(rL, "rebal", day, None, b_end)
            in_ok = all(oL["in"][i_] == want_in(m_, oL["m"][i_]) for i_, m_ in enumerate(oL["members"]))
            one_fact = ml_L["members"] == oL["members"] and all(a_ is None or b_ is None or a_ == b_ for i_ in range(4) for a_, b_ in zip(ml_L["in"][i_], oL["in"][i_]))
            ml_every = all(v_ is not None for i_, m_ in enumerate(ml_L["members"]) for k_, v_ in enumerate(ml_L["m"][i_]) if px[m_][k_] is not None)
            chk("...THE IN-FORCE FACT PER CANDLE IS THE GROUP'S ONE MEMBERSHIP, SERVED BESIDE BOTH LAYERS: 1 where the name is in force, 0 where not, none where it has no value - each member over the others and the members' lines alike, the members' lines at every candle a name has one",
                in_ok and one_fact and ml_every, (oL["in"], ml_L["in"], ml_L["m"]))
            # A NAME'S LINE BEGINS WHERE ITS INFORMATION BEGINS (member_base): H, first priced at the candle after the birth - no value before
            # it, its first value the group's line there exactly, each later one that value carried by its own closes; each member over the
            # others draws it from the same candle
            cL = columns(rL, "rebal", day, None, b_end, _c.SESSION)["c"].tolist()
            hl, ho = ml_L["m"][ml_L["members"].index("H")], oL["m"][oL["members"].index("H")]
            first_ = lambda xs: next((k_ for k_, v_ in enumerate(xs) if v_ is not None), None)
            want_h = [None if px["H"][k_] is None else cL[2] * (px["H"][k_][1] / px["H"][2][1]) for k_ in range(6)]
            h_ok = (hl[:2] == [None, None] and hl[2] == cL[2] and all(abs(hl[k_] - want_h[k_]) <= 1e-12 * abs(want_h[k_]) for k_ in range(3, 6))
                    and first_(hl) == first_(ho) == first_(px["H"]) == 2)
            chk("A NAME'S LINE BEGINS WHERE ITS INFORMATION BEGINS: H, first priced at the candle after the birth, has no members' line before it, its first value the group's line there exactly, each later one that value carried by its own closes; each member over the others draws it from the same candle",
                h_ok, (hl, want_h, cL, ho))
            word_ = lambda lay_, m_, k_: (lambda b_: None if b_ is None else lay_["held"][b_])(lay_["by"][lay_["members"].index(m_)][k_])
            g_words, h_words = [word_(oL, "G", k_) for k_ in range(6)], [word_(oL, "H", k_) for k_ in range(6)]
            import lineage as _ln_w
            held_ok = (g_words[:4] == [None] * 4 and all(w_ is not None and w_.startswith("G cluster") for w_ in g_words[4:])
                       and h_words[:2] == [None, None] and h_words[2:4] == [_ln_w.NO_CLUSTER] * 2 and h_words[4:] == [None, None]
                       and all(word_(oL, m_, k_) == word_(ml_L, m_, k_) for m_ in ("E", "F", "G", "H") for k_ in range(6) if oL["m"][oL["members"].index(m_)][k_] is not None and ml_L["m"][ml_L["members"].index(m_)][k_] is not None))
            chk("...EACH STRETCH OUT OF FORCE SAYS WHO HELD THE NAME THEN, in the clustering's own words: G after it left is in the G cluster (G and J), H before it joined in none; in force, no words; the members' lines say the same",
                held_ok, (g_words, h_words, oL["held"], ml_L["held"]))
            seam_ = lambda m_, k_: (px[m_][k_][1] / px[m_][k_ - 1][1]) / float(np.exp(AL[m_][k_] - AL[m_][k_ - 1]))
            line_ = lambda m_: oL["m"][oL["members"].index(m_)]
            seams = [(m_, k_, line_(m_)[k_] / line_(m_)[k_ - 1], seam_(m_, k_)) for m_, k_ in (("H", 4), ("G", 4))]
            was_ok = all(same_(a_, b_) for m_ in oL["members"] for a_, b_, f_ in zip(line_(m_), was_day(m_), oL["in"][oL["members"].index(m_)]) if f_ == 1)
            chk("...NO JUMP AT A SEAM, AND THE LINES IN FORCE AS THEY WERE: where H joins and where G leaves, the line moves by that candle's own changes alone (its close's over the others' mean); where in force, today's values exactly",
                all(abs(a_ - b_) <= 1e-12 * abs(b_) for _m, _k, a_, b_ in seams) and was_ok, seams)
            mG, oG = member_lines(rL, "rebal", day, S[4], b_end), each(rL, "rebal", day, PRESET, S[4], b_end)
            chk("...LISTED MEANS COUNTED AT SOME CANDLE OF THE STRETCH ASKED: from 01-08 on G, out of the cluster though it trades, is listed by neither layer; E F H by both",
                mG["members"] == oG["members"] == ["E", "F", "H"], (mG["members"], oG["members"]))
            o15 = each(rL, "rebal", quarter, PRESET, S[4], D[4][1])
            c15 = columns(rL, "rebal", quarter, S[4], D[4][1], _c.SESSION)
            e15 = c15["end"].tolist()

            def hand_15(m_, e_):                                      # inside 01-08 under way: the others' value at 01-07's end plus the mean change since of those with a record since, each to its last close by e (none with one: the average holds)
                own_ = [c_ for s_, (_o, c_) in rows15[m_].items() if XT.span(cal, s_, quarter)[1] == e_]   # in force or not: one definition
                ch_, based = [], False
                for o_ in mem_at(4):
                    if o_ == m_ or lv(o_, 3) is None:
                        continue
                    based = True
                    since_ = [c_ for s_, (_o, c_) in sorted(rows15[o_].items()) if XT.span(cal, s_, quarter)[1] <= e_]
                    if since_:                                        # a member with no record since its level enters no change (unknown is not zero)
                        ch_.append(float(np.log(since_[-1])) - lv(o_, 3))
                if not own_ or not based:
                    return None
                return own_[0] / (100.0 * float(np.exp(AL[m_][3] + (sum(ch_) / len(ch_) if ch_ else 0.0) - AL[m_][1])))
            in15 = all(same_(o15["m"][i_][k_], hand_15(m_, e_)) for i_, m_ in enumerate(o15["members"]) for k_, e_ in enumerate(e15))
            chk("...INSIDE A CANDLE OF THE RECIPE'S SIZE UNDER WAY, right after the re-forming: at each quarter-hour of 01-08 each name is its own close over the others' value at 01-07's end times the mean growth since of the others now in force (H counted, G not) - G, trading but out of force over the whole stretch asked, is not listed (listed means counted)",
                len(e15) >= 3 and in15 and "G" not in o15["members"] and any(v_ is not None for v_ in o15["m"][o15["members"].index("H")]),
                (o15["m"], [[hand_15(m_, e_) for e_ in e15] for m_ in o15["members"]]))
            oLw = each(rL, "rebal", wk, PRESET, None, b_end)
            cLw = columns(rL, "rebal", wk, None, b_end, _c.SESSION)["end"].tolist()
            sharedL = [(e_, kw_) for kw_, e_ in enumerate(cLw) if e_ in ends_L]
            chk("...TWO SIZES AGREE AT EVERY SHARED END across the re-forming: the lineage's preset at the week reads, at each end both hold, what it reads at the day",
                len(sharedL) >= 1 and all(same_(oLw["m"][i_][kw_], oL["m"][i_][ends_L.index(e_)]) for i_ in range(4) for e_, kw_ in sharedL), (sharedL, oLw["m"]))
            # A LINE THAT REACHES BACK READS EACH MEMBER'S OWN CANDLES BEFORE THE VIEW: the SMA 2 of each member ÷ the others, asked over 01-07 ..
            # 01-10, by hand from each member's own last two candles' values (a name with no candle of its own at a candle steps nothing there)
            def hand_sma2(m_, k_):
                own_k = [q_ for q_ in range(6) if px[m_][q_] is not None]
                if k_ not in own_k or own_k.index(k_) < 1:
                    return None
                w_ = [hand_day(m_)[q_] for q_ in own_k[own_k.index(k_) - 1:own_k.index(k_) + 1] if hand_day(m_)[q_] is not None]
                return sum(w_) / len(w_) if w_ else None
            s2 = each(rL, "rebal", day, "sma:2(close~/~othersgeo)", S[3], b_end)
            s2_ok = [(m_, k_ + 3, a_, hand_sma2(m_, k_ + 3)) for i_, m_ in enumerate(s2["members"]) for k_, a_ in enumerate(s2["m"][i_])]
            chk("A LINE THAT REACHES BACK READS EACH MEMBER'S OWN CANDLES BEFORE THE VIEW: the SMA 2 of each member ÷ the others over 01-07 .. 01-10, by hand from each one's own last two candles (G, H and F with gaps of their own)",
                len(s2_ok) >= 9 and sum(1 for x_ in s2_ok if x_[2] is not None) >= 6 and all(same_(a_, b_) for _m, _k, a_, b_ in s2_ok), [x_ for x_ in s2_ok if not same_(x_[2], x_[3])] or s2_ok)
            # A LINE'S PAST NEVER MOVES: the others' geometric average and the lines made over it, made through 01-06 (the world then: its clock
            # there, the clustering's first period alone) and made again through 01-10 (G leaves and H joins at the re-forming after 01-07) -
            # every value through 01-06 the same, member by member
            now_was, births_was = XT.now_ns, _ln.BIRTHS
            past_lines = (PRESET, "sma:2(close~/~othersgeo)", "sma:2(close)~/~sma:2(othersgeo)")
            try:
                XT.now_ns, _ln.BIRTHS = (lambda: int(D[2][1])), bs_l[:1]
                _MEMBERS.clear(); _GEO.clear(); _PATHS.clear(); _ln._TABLES.clear()
                early_p = len(members_of(rL, XT.reach(cal, XT.now_ns(), day), _c.SESSION).periods())
                early = {ln_: each(rL, "rebal", day, ln_, None, int(D[2][1])) for ln_ in past_lines}
            finally:
                XT.now_ns, _ln.BIRTHS = now_was, births_was
                _MEMBERS.clear(); _GEO.clear(); _PATHS.clear(); _ln._TABLES.clear()
            late = {ln_: each(rL, "rebal", day, ln_, None, b_end) for ln_ in past_lines}
            late_p = len(members_of(rL, XT.reach(cal, XT.now_ns(), day), _c.SESSION).periods())
            kept_ = [(ln_, m_, k_, a_, late[ln_]["m"][late[ln_]["members"].index(m_)][k_]) for ln_ in past_lines for i_, m_ in enumerate(early[ln_]["members"]) for k_, a_ in enumerate(early[ln_]["m"][i_])]
            chk("A LINE'S PAST NEVER MOVES: the preset, its smoothing and the ratio of the smoothings over the lineage, made with the world through 01-06 (one period) and again through 01-10 (G leaves, H joins after it) - every value through 01-06 the same, member by member",
                early_p == 1 and late_p == 2 and len(kept_) >= 9 and sum(1 for x_ in kept_ if x_[3] is not None) >= 6 and all(same_(a_, b_) for _l, _m, _k, a_, b_ in kept_),
                (early_p, late_p, [x_ for x_ in kept_ if not same_(x_[3], x_[4])]))
        finally:
            _ln.TREES, _ln.BIRTHS, _ln.MATRIX, _ln.TABLE_DIR, _ln.VERSION = ln_was
            _ln._TABLES.clear()
    finally:
        _world.matrix, dq._load, dq._load_full, sel.members = real
        _PATHS.clear()
        _FIRSTS.clear()
        _GEO.clear()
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
    # A HEADER SAYS WHOSE MEMBERS IT NAMES AND AS OF WHEN: members over time by hand - A B C from 1 s, A B D from 5 s, A D E from 6.5 s
    class _Hand(Members):
        def __init__(self, periods, starts):
            self._p, self.starts = periods, np.asarray(starts, dtype=np.int64)

        def periods(self):
            return self._p
    S_ = 1_000_000_000
    P3 = [(1 * S_, ["A", "B", "C"]), (5 * S_, ["A", "B", "D"]), (int(6.5 * S_), ["A", "D", "E"])]
    late = _Hand(P3, [0, 2 * S_, 4 * S_])                       # the last candle begins at 4 s: it reads A B C
    chk("A CHANGE NO CANDLE HAS SHOWN YET (Members.unshown): at 5.5 s the members born at 5 s, after the last candle began - C left, D joined; at 3 s, the members the last candle reads: none; with a candle begun at 6 s, none at 6 s; with no candle, none",
        late.unshown(int(5.5 * S_)) == {"at": 5 * S_, "left": ["C"], "joined": ["D"]} and late.unshown(3 * S_) is None
        and _Hand(P3, [0, 6 * S_]).unshown(6 * S_) is None and _Hand(P3, []).unshown(6 * S_) is None,
        (late.unshown(int(5.5 * S_)), late.unshown(3 * S_), _Hand(P3, [0, 6 * S_]).unshown(6 * S_)))
    shown = _Hand(P3, [0, 2 * S_, 6 * S_])                      # the last candle begins at 6 s: it reads A B D
    of_was = globals()["members_of"]
    globals()["members_of"] = lambda recipe, b, parts: shown
    try:
        rH = lambda ms: {"kind": "lineage", "set": "sp500", "window": "all", "res": XT.size_named(1, "day"), "cadence": XT.size_named(1, "week"), "id": "r.0", "as_of": ms}
        h3, h7 = header(rH(3_000)), header(rH(7_000))
    finally:
        globals()["members_of"] = of_was
    chk("A HEADER SAYS WHOSE MEMBERS IT NAMES AND AS OF WHEN (header): chosen at 3 s it names A B C, since 1 s - the members at the moment its recipe is chosen at, not the last candle's A B D - and nothing unshown; chosen at 7 s, A D E since 6.5 s, the change from the last candle's A B D said (B left, E joined, at 6.5 s)",
        h3 == {"members": ["A", "B", "C"], "since": 1_000, "unshown": None}
        and h7 == {"members": ["A", "D", "E"], "since": 6_500, "unshown": {"at": 6_500, "left": ["B"], "joined": ["E"]}}, (h3, h7))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
