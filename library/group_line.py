"""THE LINE OF A GROUP (the world program's step 4b, 2026-10-13): a ranked basket, a co-move cluster or a sector - a recipe
(library/selection.py) - drawn, read by indicators and traded as ONE closes-only series, built from the world matrix by one rule at
every candle size.

  THE PATH. The group was chosen from candles of its recipe's size (`res`) ended by its moment; it is BOUGHT at the open of the first
  candle of that size beginning at or after that moment, and its line is REBALANCED AT EACH CANDLE OF THAT SIZE: at every candle's end the level is the previous end's
  level times the mean of the members' close / previous close over the members priced at both (fewer than two: no value; the next
  candle compounds from the level held). The line carries its whole past (prices before the basket existed are
  not forward-looking - only trading there would be), scaled so that its value AT THE PURCHASE CANDLE'S OPEN - the previous end's level
  times the mean of open / previous close - is 100. BOUGHT AND HELD (`hold`): equal dollars in every member with an open at the
  purchase candle; from there 100 times the mean of each member's last price / its purchase open (a member that stops trading keeps
  its last close); before it the rebalanced past, scaled to meet the held line at the purchase candle's end.

  INSIDE A CANDLE OF THE RECIPE'S SIZE (a chart or a strategy at a finer size): the value at a moment is the level at the last candle of
  the recipe's size ended by then, times the mean of each member's last price inside the candle under way / its close at that last
  end, over the members that have traded in the candle under way by then (fewer than two: no value) - so a finer candle ending where a
  candle of the recipe's size ends reads exactly its level; held: 100 times the mean of last price / purchase open. At a coarser size
  the value at a candle's end is the path's value there. No code here reads a size: the recipe names one, the chart names one, and the
  same arithmetic runs over whichever candles those are.

  THE DATA: the members' own candles from the world matrix (world.matrix over the named ids: each security's own cells, member of any
  index or not; a stretch reaching the clock is the matrix's own business - the settled stretch kept, the slot under way built from the
  feed's tail), so the candle under way is the line's too.

  columns(recipe, hold, size, t0, t1, parts) -> {start, end, c (closes alone)}     candles(...) -> the one candle dict (candles.dicts)
  records(recipe, hold) -> the engine's records of the line (candles.LineRecord at the recipe's size and at the finest size)

Run: python group_line.py (rigs on matrices built in memory)."""
import sys
import threading
from collections import OrderedDict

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


class Path:
    """THE LINE AT ITS RECIPE'S SIZE over the whole history to the moment b: the candles' starts and ends, the members' opens and closes
    (n x m), the level at each candle's end (`L`, NaN where none), and what the inside rule needs - the rebalanced levels before scaling
    (`eq`), the scale (`scale`), the purchase slot (`p`, None when none has begun by b), the members bought and their purchase opens
    (`base`, NaN for a member not bought) and `hold`."""

    def __init__(self, recipe, hold, b, parts):
        r = sel.check(recipe)
        self.ids = sel.members(r)
        self.hold = bool(hold)
        self.bought_at = sel.bought(r)
        ds = dq._load()                                               # the line's candles in the world as it stands (today's units; the members were chosen as of the recipe's moment)
        mx = ds["matrix"]
        self.starts, self.ends, self.O, self.C, self.names = _cells(ds, self.ids, r["res"], int(mx["starts"][0]), b, parts)
        C, O = self.C, self.O
        n, m = C.shape
        prev, cur = C[:, :-1], C[:, 1:]
        ok = (prev > 0) & (cur > 0)
        mean = _mean_ratio(cur, prev, ok)                             # the step from each candle's end to the next
        valid = ~np.isnan(mean)
        eq = np.full(m, np.nan)
        if valid.any():
            g = np.cumprod(np.where(valid, np.nan_to_num(mean, nan=1.0), 1.0))   # the mean of close / previous close is the step's factor
            eq[1:] = np.where(valid, 100.0 * g, np.nan)
            eq[int(np.argmax(valid))] = 100.0                         # the base: the end before the first step with two members priced
        self.eq = eq
        self.last = np.where(_ffill_index(C) >= 0, np.take_along_axis(C, np.maximum(_ffill_index(C), 0), axis=1), np.nan)   # each member's last close by each candle's end (NaN before its first)
        p = int(np.searchsorted(self.starts, self.bought_at, side="left"))
        self.p = p if p < m else None
        self.base = np.full(n, np.nan)
        self.scale = 1.0
        L = eq.copy()
        at_open = float("nan")                                        # the line's value at the purchase open before any scaling: the previous end's level x the mean of open / previous close
        if self.p is not None:
            at_open = eq[p]
            if p >= 1 and eq[p - 1] == eq[p - 1]:
                oko = (C[:, p - 1] > 0) & (O[:, p] > 0) & (C[:, p] > 0)
                ratio = _mean_ratio(O[:, p:p + 1], C[:, p - 1:p], oko[:, None])[0]
                if ratio == ratio:
                    at_open = eq[p - 1] * ratio
        open_level = at_open                                          # the line's value at the purchase open as drawn (100 once scaled)
        if self.p is not None:
            if self.hold:
                bought = (O[:, p] > 0) & (C[:, p] > 0)
                if bought.sum() >= 2:
                    self.base = np.where(bought, O[:, p], np.nan)
                    last = C[:, p:]
                    idx = _ffill_index(last)
                    px = np.take_along_axis(last, np.maximum(idx, 0), axis=1)
                    okh = (idx >= 0) & bought[:, None]
                    held = _mean_ratio(px, self.base[:, None], okh) * 100.0
                    if eq[p] == eq[p] and held[0] == held[0]:
                        self.scale = held[0] / eq[p]                   # the past meets the held line at the purchase candle's end
                    L = np.concatenate([eq[:p] * self.scale, held])
                    open_level = 100.0                                # equal dollars at the purchase opens: the held line is 100 there
            else:
                if at_open == at_open and at_open > 0:
                    self.scale = 100.0 / at_open
                    open_level = 100.0
                L = eq * self.scale
        self.L = L
        # price scaled to meet the line at the moment the line takes it on - the purchase open, where every member bought is worth the
        # line's value there (100), or, before any purchase, the first candle's end at which it is priced and the line has a level.
        # mbase: that price; mref: the line's value there; NaN for a member the line never takes on (no open at the purchase). Its level
        # at any size is mref x close / mbase - the line's own arithmetic, so after a purchase, bought and held, the line IS their mean.
        self.mbase = np.full(n, np.nan)
        self.mref = np.full(n, np.nan)
        if self.p is not None and open_level == open_level and open_level > 0 and bool((O[:, p] > 0).any()):   # the purchase has opened: the line took them on there
            self.mbase = np.where(O[:, p] > 0, O[:, p], np.nan)
            self.mref[:] = open_level
        elif valid.any():                                                 # no purchase yet (none begun by b, or its candle has not opened): each member where the line first took it on
            k0 = int(np.argmax(valid))
            for i in range(n):
                ks = np.flatnonzero((C[i, k0:] > 0) & ~np.isnan(L[k0:]))
                if len(ks):
                    k = k0 + int(ks[0])
                    self.mbase[i] = C[i, k]
                    self.mref[i] = L[k]

    def inside(self, q, px, traded):
        """The value inside candle q of the recipe's size: `px` each member's last price (n x k), `traded` whether it counts (n x k)."""
        if self.hold and self.p is not None and q >= self.p:
            okh = traded & ~np.isnan(self.base)[:, None]
            return _mean_ratio(px, self.base[:, None], okh) * 100.0
        if q < 1 or self.eq[q - 1] != self.eq[q - 1]:
            return np.full(px.shape[1], np.nan)
        ref = self.C[:, q - 1]
        okr = traded & (ref > 0)[:, None]
        return self.eq[q - 1] * self.scale * _mean_ratio(px, ref[:, None], okr)


_PATHS = OrderedDict()                                           # (recipe, hold, parts, the moment reached, the dataset) -> its Path
_LOCK = threading.Lock()


def path(recipe, hold, b, parts):
    key = (sel.encode(recipe), bool(hold), tuple(parts), int(b), dq._load_full()["mtime"])
    with _LOCK:
        hit = _PATHS.get(key)
        if hit is not None:
            _PATHS.move_to_end(key)
            return hit
    P = Path(recipe, hold, b, parts)
    with _LOCK:
        _PATHS[key] = P
        while len(_PATHS) > 32:
            _PATHS.popitem(last=False)
    return P


def columns(recipe, hold, size, t0=None, t1=None, parts=_c.SESSION):
    """THE LINE'S CANDLES OF `size` OVER [t0, t1) (nanoseconds; None open) as columns {start, end, c} - closes alone (o h l v vw NaN, n 0):
    at each candle's end the path's level when no candle of the recipe's size is under way there, else the inside rule over the members'
    candles of `size` since that candle began."""
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = lambda size_: (lambda s: now if s is None else max(now, int(s[1])))(XT.span(cal, now, size_))   # the data reaches the end of the slot under way at the clock: asked whole, filled so far (the world's live row)
    P = path(recipe, hold, reach(sel.check(recipe)["res"]), parts)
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
    starts, ends, _O, C, _names = _cells(dq._load(), P.ids, size, a, b, parts)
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
            if P.hold and P.p is not None and qq >= P.p:
                before = P.last[:, qq - 1][:, None] if qq >= 1 else np.full((C.shape[0], 1), np.nan)
                last = np.where(idx >= 0, px, before)                 # held: a member's last price by then - its candle inside the one under way, else its last close before it
                inside[sel_] = P.inside(int(qq), last[:, sel_], ~np.isnan(last[:, sel_]))
            else:
                inside[sel_] = P.inside(int(qq), px[:, sel_], traded[:, sel_])
        vals = np.where(under, inside, vals)
    keep = show & ~np.isnan(vals)
    lev = np.zeros((0, len(starts)))
    if C.shape[0] == len(P.mbase):
        with np.errstate(invalid="ignore", divide="ignore"):
            lev = np.where(C > 0, P.mref[:, None] * C / P.mbase[:, None], np.nan)   # each member's own line in the line's units (Path.mbase / mref) at this size's closes: a point where it has a candle
    return _closes_only(starts[keep], ends[keep], vals[keep], lev[:, keep])


def _closes_only(starts, ends, c, m=None):
    n = len(starts)
    nan = np.full(n, np.nan)
    return {"start": np.asarray(starts, dtype=np.int64), "end": np.asarray(ends, dtype=np.int64), "o": nan.copy(), "h": nan.copy(), "l": nan.copy(),
            "c": np.asarray(c, dtype=np.float64), "v": nan.copy(), "vw": nan.copy(), "n": np.zeros(n),
            "m": np.zeros((0, n)) if m is None else np.asarray(m, dtype=np.float64)}   # m: the members' own lines (members x candles), NaN where a member has no candle


def candles(recipe, hold, size, t0=None, t1=None, eth="0"):
    """The line's candles of `size` over [t0, t1) as the one candle dict (candles.dicts), the parts of the trading day the chart shows."""
    parts, _pool = _c.parts_of_eth(eth)
    cols = columns(recipe, hold, size, t0, t1, parts)
    rows = _c.dicts(cols)
    M = cols["m"]
    if M.shape[0] and M.shape[1] == len(rows):
        for j, row in enumerate(rows):
            row["m"] = [None if v != v else float(v) for v in M[:, j].tolist()]   # EACH MEMBER'S OWN LINE (2026-10-27): its level at this candle's end, in the members' order (the reply names them)
    return rows


def records(recipe, hold):
    """THE ENGINE'S RECORDS OF THE LINE: its candles at the recipe's size and at the finest size there is (the door builds every other
    size from them, as a security's), worked out for the trading days asked (candles.LineRecord); the files they read are the members'."""
    r = sel.check(recipe)
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    s_now = XT.span(cal, now, r["res"])
    P = path(r, hold, now if s_now is None else max(now, int(s_now[1])), _c.SESSION)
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
    make = lambda size: (lambda t0, t1: columns(r, hold, size, t0, t1, _c.SESSION))
    return [_c.LineRecord(r["res"], make(r["res"]), cal, first_start, files), _c.LineRecord(_c.FINEST, make(_c.FINEST), cal, first_inside, files)]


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
    """The line by hand on matrices built in memory: the rebalanced line and its scale at the purchase open, bought and held with its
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
    px = {"A": [(10, 10), (16, 20), (20, 10), (10, 12), (12, 12), (12, 15)],
          "B": [(50, 50), (40, 50), (50, 50), (50, 55), (55, 55), (55, 44)],
          "C": [(5, 5), (5, 5), (5, 6), None, (6, 6), (6, 3)]}
    of = lambda nm: {S[k]: v for k, v in enumerate(px[nm]) if v is not None}

    def fold(nm, size):                                           # the rig's candles of a coarser size from its trading days: the first open, the last close
        out = {}
        for s, (o, c) in sorted(of(nm).items()):
            w = XT.span(cal, s, size)[0]
            out[w] = (out[w][0], c) if w in out else (o, c)
        return out
    real = (_world.matrix, dq._load, dq._load_full, sel.members, sel.bought)
    fake_ds = {"matrix": {"starts": np.array(S, dtype=np.int64), "ends": np.array([e for _s, e in D], dtype=np.int64)}, "mtime": 1.0}
    _pre, open15, close15, _post = XT.parts_at(cal, S[2])          # 01-06's session: A trades in its 2nd and 4th quarter-hours, B in its 3rd, C never
    q15 = [s for s, _e in XT.slots(cal, open15, close15, "15m", _c.SESSION)]
    rows15 = {"A": {q15[1]: (21.0, 22.0), q15[3]: (18.0, 18.0)}, "B": {q15[2]: (48.0, 46.0)}, "C": {}}
    try:
        _world.matrix = lambda ds, kind, floor, size, a, b, parts, ids=None, flow=False: _rig_matrix(list(ids), size, a, b, parts, (lambda nm: rows15.get(nm, {})) if XT.nests(cal, size, day) and size != day else (lambda nm: fold(nm, size)))
        dq._load = lambda: fake_ds
        dq._load_full = lambda: fake_ds
        R = {"kind": "sector", "set": "sp500", "as_of": D[1][1] // 1_000_000, "name": "x", "res": day}   # chosen at 01-03's end: bought at 01-06's open
        sel.members = lambda r: ["A", "B", "C"]
        sel.bought = lambda r: S[2]
        b_end = D[5][1]
        cols = columns(R, False, day, None, b_end, _c.SESSION)
        # the rebalanced steps: 01-02 -> 01-03: A 10->20 (+100%), B 50->50, C 5->5: mean 1/3 -> eq 100, 133.33; 01-03 -> 01-06: A 20->10 (-50%), B 0, C 5->6 (+20%): mean -0.1 -> 120;
        # 01-06 -> 01-07: C has no candle: A 10->12 (+20%), B 50->55 (+10%): mean 0.15 -> 138; 01-07 -> 01-08: A 0, B 0 (C's previous missing): 138; 01-08 -> 01-10: A +25%, B -20%, C -50%: mean -0.15 -> 117.3
        eq = [100.0, 100 * 4 / 3, 120.0, 138.0, 138.0, 117.3]
        at_open = eq[1] * ((20 / 20 + 50 / 50 + 5 / 5) / 3)       # the purchase open 01-06: the previous end's level x the mean of open / previous close = 133.33 x 1
        want = [100.0 * v / at_open for v in eq]
        got = cols["c"].tolist()
        chk("the rebalanced line at its recipe's size: compounded candle by candle over the members priced at both ends, 100 at the purchase candle's open",
            [round(v, 9) for v in got] == [round(v, 9) for v in want] and cols["start"].tolist() == S, (got, want))
        chk("closes alone", np.isnan(cols["o"]).all() and np.isnan(cols["v"]).all())
        hc = columns(R, True, day, None, b_end, _c.SESSION)["c"].tolist()
        # bought at 01-06's opens: A 20, B 50, C 5. 01-06 end: (10/20 + 50/50 + 6/5) / 3 x 100 = 90; 01-07: C keeps 6 -> (12/20 + 55/50 + 6/5)/3 = 96.67; 01-08: same 96.67; 01-10: (15/20 + 44/50 + 3/5)/3 = 74.33
        held = [90.0, 100 * (0.6 + 1.1 + 1.2) / 3, 100 * (0.6 + 1.1 + 1.2) / 3, 100 * (0.75 + 0.88 + 0.6) / 3]
        past = [v * held[0] / eq[2] for v in eq[:2]]                 # the past meets the held line at the purchase candle's end (eq there 120)
        chk("bought and held: equal dollars at the purchase opens, a member without a candle kept at its last close, the past scaled to meet it",
            [round(v, 9) for v in hc] == [round(v, 9) for v in past + held], hc)
        # EACH MEMBER'S OWN LINE (2026-10-27): bought and held from 01-06's opens (A 20, B 50, C 5), a member's level is 100 x its close / its purchase
        # open at every candle - 01-02: A 50, B 100, C 100; 01-06: A 50, B 100, C 120 (their mean 90 = the line); 01-07: C has no candle, no point
        hm = columns(R, True, day, None, b_end, _c.SESSION)["m"]
        mA = [100 * c / 20 for _o, c in px["A"]]; mB = [100 * c / 50 for _o, c in px["B"]]; mC = [100 * v[1] / 5 if v else None for v in px["C"]]
        got_m = [[None if x != x else round(x, 9) for x in col] for col in hm.T.tolist()]
        chk("each member's own line, bought and held: 100 x its close over its purchase open at every candle, none where it has no candle; their mean is the line where all are priced",
            got_m == [[round(a_, 9), round(b_, 9), None if c_ is None else round(c_, 9)] for a_, b_, c_ in zip(mA, mB, mC)]
            and all(abs(float(np.sum(hm[:, k])) / 3 - hc[k]) < 1e-9 for k in (2, 5)), (got_m, hc))
        rm = columns(R, False, day, None, b_end, _c.SESSION)["m"]
        chk("rebalanced, the members' lines are the same (the line is 100 at the purchase open either way)", np.array_equal(np.nan_to_num(rm, nan=-1.0), np.nan_to_num(hm, nan=-1.0)))
        nxt = XT.begun_from(cal, D[5][1], day)[0]                         # a recipe chosen at 01-10's end: bought at the next open, a candle the data has not opened
        R2 = dict(R, as_of=D[5][1] // 1_000_000); sel.bought = lambda r: nxt
        um = columns(R2, True, day, None, b_end, _c.SESSION)["m"]
        sel.bought = lambda r: S[2]
        chk("before the purchase has opened, each member meets the line where the line first took it on (01-02's end, 100): A 100 x close / 10 = 150 at 01-10, B 88; their mean at 01-03 is the line's 133.33",
            abs(um[0, 5] - 150.0) < 1e-9 and abs(um[1, 5] - 88.0) < 1e-9 and abs(float(np.sum(um[:, 1])) / 3 - 100 * 4 / 3) < 1e-9, um)
        m15 = columns(R, True, "15m", S[2], D[2][1], _c.SESSION)
        by_m = dict(zip(m15["start"].tolist(), [list(col) for col in m15["m"].T.tolist()]))
        isn = lambda v: v != v
        chk("inside the purchase candle at 15 minutes: a member's point where it has a candle (A 110 then 90, B 92), none elsewhere, C never",
            isn(by_m[q15[0]][0]) and isn(by_m[q15[0]][1]) and abs(by_m[q15[1]][0] - 110.0) < 1e-9 and isn(by_m[q15[1]][1]) and abs(by_m[q15[2]][1] - 92.0) < 1e-9
            and isn(by_m[q15[2]][0]) and abs(by_m[q15[3]][0] - 90.0) < 1e-9 and all(isn(v[2]) for v in by_m.values()), by_m)
        # INSIDE A CANDLE: 15-minute candles of 01-06 (eq at 01-03's end 133.33 x scale; C's previous close 5, A's 20, B's 50)
        sc = 100.0 / at_open
        c15 = columns(R, False, "15m", S[2], D[2][1], _c.SESSION)
        by = dict(zip(c15["start"].tolist(), c15["c"].tolist()))
        chk("inside the candle under way: before two members have traded in it, no value (the first quarter-hour none; the second A alone none)", q15[0] not in by and q15[1] not in by)
        chk("...in the third A (22) and B (46) have traded: 133.33 x mean(22/20, 46/50) x the scale; in the fourth A's 18 replaces its 22; C never trades, never counts; the value holds to the session's end",
            abs(by[q15[2]] - eq[1] * sc * ((22 / 20 + 46 / 50) / 2)) < 1e-9 and abs(by[q15[3]] - eq[1] * sc * ((18 / 20 + 46 / 50) / 2)) < 1e-9 and abs(by[q15[10]] - by[q15[3]]) < 1e-9, by)
        h15 = columns(R, True, "15m", S[2], D[2][1], _c.SESSION)
        hb = dict(zip(h15["start"].tolist(), h15["c"].tolist()))
        chk("held, inside: 100 x the mean of last price / purchase open over the members priced - the second quarter-hour A 22/20 with B and C at their last closes (50/50, 5/5): 103.33; the fourth (18/20 + 46/50 + 1)/3",
            abs(hb[q15[1]] - 100 * (22 / 20 + 1 + 1) / 3) < 1e-9 and abs(hb[q15[3]] - 100 * (18 / 20 + 46 / 50 + 1) / 3) < 1e-9, hb)
        wk = columns(R, False, "1W", None, b_end, _c.SESSION)
        chk("a coarser size reads the path's value at its candles' ends (the week of 01-02 .. 01-03 ends at 01-03's level, the next at 01-10's)",
            [round(v, 9) for v in wk["c"].tolist()] == [round(want[1], 9), round(want[5], 9)], wk["c"].tolist())
        R15 = dict(R, res="15m", as_of=q15[2] // 1_000_000)        # chosen from quarter-hour candles to the third one of 01-06: bought at the open of the next
        sel.bought = lambda r: q15[2]
        c2 = columns(R15, False, "15m", S[2], D[2][1], _c.SESSION)
        chk("a recipe of quarter-hour candles makes a quarter-hour path: with no two members priced at consecutive candles there is no level (unknown is not zero)", not len(c2["c"]), c2["c"])
        sel.bought = lambda r: S[2]                                   # the day recipe's own purchase again (2026-10-17: the quarter-hour one set above leaked into this check, hidden on a weekday by the path cache - its key the end of the candle under way at the clock; on a weekend there is none, the key was the raw clock, and the day recipe was rebuilt bought at 01-07)
        recs = records(R, False)
        chk("the engine's records: one at the recipe's size, one at the finest; the first's candles equal the columns", [r_.size for r_ in recs] == [day, _c.FINEST]
            and recs[0].read(cal.index("2025-01-02"), cal.index("2025-01-10"))["c"].tolist() == got)
        chk("the record at the recipe's size begins at the first candle with a level (01-02); the finest begins at the candle after it (01-03) - the inside rule reads the level before its candle, so a run at a finer size starts there and never asks a day the line cannot price",
            recs[0].first() == cal.index("2025-01-02") and recs[1].first() == cal.index("2025-01-03") and recs[1].held(cal.index("2025-01-02"), cal.index("2025-01-02")) == set(), (recs[0].first(), recs[1].first()))
    finally:
        _world.matrix, dq._load, dq._load_full, sel.members, sel.bought = real
        _PATHS.clear()
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
