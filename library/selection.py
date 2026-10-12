"""THE SELECTION LAYER (2026-10-08: model the world, then make wrong impossible): a group of names a strategy trades -
a ranked basket, a co-move cluster, a GICS sector - is a FACT born at a moment: the top names by a measure, a node of the clustering, a
sector's members, each of the universe as it stood then. It enters as its RECIPE and is computed here inside dataset_query.as_of(the
day it is chosen from): nothing after that day can reach it - not checked, impossible. The page names the recipe; it never hands over a
list of names. EVERYTHING IS A POINT IN TIME (2026-10-11): the recipe names a MOMENT (`as_of`, epoch ms); the group is chosen
from the trading days that have ENDED by then (a 1-day candle is known once its day has ended - chosen_on), it exists from that moment
(born - never stamped at a close), and it is bought at the open of the candle after the last one it was chosen from (first_day).

  rank     {"kind": "rank", "set", "as_of", "measure", "window", "lo", "hi"[, "cw"]}  - the names in the universe ON the
           close that have the measure there, highest first (ties in the dataset's record order), ranks lo..hi (1-based, inclusive); "cw" = the
           crowd window of the measure that has one (rscrowd)
  cluster  {"kind": "cluster", "set", "as_of", "window", "res", "node", "own"}  - the co-move tree over the `window` (a size: the
           calendar's unit back from the moment) of `res` candles ending at the moment; node = its id there; own = the node's own
           atoms (the "all clusters" box), else its whole membership
  sector   {"kind": "sector", "set", "as_of", "name"}  - the universe's members on the close whose sector is `name`
  The universe is `set` with the dataset's one dollar-volume floor (dataset_query.FLOOR) - nobody chooses it, so no recipe names it.

  members(recipe) -> [tickers]      chosen_on(recipe) -> the trading day its data ends with
  born(recipe) -> the moment it exists (nanoseconds: its recipe's)      first_day(recipe) -> the session it is bought at the open of
  ranking(set, as_of, measure, window, cw) -> [(name, value)] for every name with the measure on the day chosen from, highest first (the
  treemap's ranked baskets are cut from this one list, its tiles sized by these values)

Run: python selection.py (rigs on a constructed dataset; --real checks against the treemap's own derivations)."""
import base64
import bisect
import json
import math
import sys
import threading
from collections import OrderedDict

import dataset_query as dq
import exchange_time as XT

KINDS = ("rank", "cluster", "sector")


def decode(b64):
    """A recipe as the page sends it: url-safe base64 of its JSON."""
    return check(json.loads(base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8")))


def encode(recipe):
    return base64.urlsafe_b64encode(json.dumps(check(recipe), sort_keys=True, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


def check(r):
    """A recipe whole, or ValueError naming what is missing - never a default filled in."""
    if not isinstance(r, dict) or r.get("kind") not in KINDS:
        raise ValueError("a group's recipe is one of %s: %r" % (", ".join(KINDS), r))
    need = {"rank": ("set", "as_of", "measure", "window", "res", "lo", "hi"), "cluster": ("set", "as_of", "window", "res", "node", "own"),
            "sector": ("set", "as_of", "name")}[r["kind"]]
    missing = [k for k in need if r.get(k) is None]
    if missing:
        raise ValueError("a %s recipe names %s: %r" % (r["kind"], ", ".join(missing), r))
    if r["kind"] == "rank" and not (1 <= int(r["lo"]) <= int(r["hi"])):
        raise ValueError("ranks run 1 ..: %r" % r)
    if r["kind"] in ("rank", "cluster"):
        try:
            XT.size_of(str(r["window"]))                                   # the window is a size: the calendar's unit counted back from the moment (a recipe saved with a count of days is refused: make it again)
        except ValueError:
            raise ValueError("a %s recipe's window is a size, the calendar's unit back from its moment (1M, 3M, 1W ..): %r" % (r["kind"], r["window"]))
        try:
            XT.size_of(str(r["res"]))
        except ValueError:
            raise ValueError("a %s recipe's res is a candle size (1D, 15m ..): %r" % (r["kind"], r["res"]))
    if isinstance(r["as_of"], bool) or not isinstance(r["as_of"], int):
        raise ValueError("a recipe's as_of is a moment (epoch milliseconds): %r" % (r["as_of"],))
    return r


def _ended_by(at):
    """The last trading day the dataset holds that has ENDED by the moment `at` (epoch ms): a trading day is its whole date in New York
    time, so the day the moment lies in has not."""
    import exchange_time as XT
    t = int(at) * 1_000_000
    on = XT.wall(t)[:10]
    held = dq._load_full()["dates"]
    k = bisect.bisect_left(held, on) - 1
    if k < 0:
        raise ValueError("no trading day had ended by %s" % XT.wall(t))
    return held[k]


def chosen_on(recipe):
    """The trading day a group's data ends with: the last one ended by its recipe's moment."""
    return _ended_by(check(recipe)["as_of"])


def _num(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))


def ranking(set_kind, as_of, measure, window, cw=None, res=None, cwres=None):
    """[(name, value)] for every name in the universe on the last trading day ended by the moment `as_of` (epoch ms) with `measure` there,
    highest first - computed in the world as of that day. In
    the universe on the day, not merely once in the window (2026-10-08: a name delisted two months before - Genesis Healthcare, last traded
    2021-03-25 - still had a beta over the part of the window it traded, and ranked #3 on 2021-05-26)."""
    import derivations as dv
    if measure == "cmw":
        raise ValueError("co-move weight is the ego frame's share, not a measure of the universe: nothing to rank by")
    with dq.as_of(_ended_by(as_of)) as ds:
        H = len(ds["dates"]) - 1
        b = int(ds["ends"][H])                                             # the end of the last trading day ended by the moment: the stretch is judged there
        n, _unit = XT.size_of(str(window))
        a = XT.back(XT.Calendar.xnys(), b, n, "1" + str(window)[len(str(n)):])   # the recipe's window: the calendar's unit counted back from it, laid by the one cut
        vals = dv.compute(measure, set_kind, dq.FLOOR, res or dq.SIZE, a, b, cw=cw, cwres=cwres)
        vals = {t: (v.get("v") if isinstance(v, dict) else v) for t, v in vals.items()}
        order = [m["t"] for m in ds["recs"] if _num(vals.get(m["t"])) and m["first"] <= H <= m["last"] and dq.umask(ds, m, set_kind, dq.FLOOR)[H - m["first"]]]
        order.sort(key=lambda t: -vals[t])                 # stable: ties keep the dataset's record order
        return [(t, float(vals[t])) for t in order]


def _node(nd, nid):
    if nd.get("id") == nid:
        return nd
    for c in nd.get("children") or []:
        hit = _node(c, nid)
        if hit is not None:
            return hit
    return None


_KEPT = OrderedDict()                              # (recipe, dataset mtime) -> its members: a chart asks for its group several times
_KEPT_LOCK = threading.Lock()


def members(recipe):
    """The group's names, computed from its recipe in the world as of the day it is chosen from (kept per recipe and dataset)."""
    key = (encode(recipe), dq._load_full()["mtime"])
    with _KEPT_LOCK:
        if key in _KEPT:
            _KEPT.move_to_end(key)
            return list(_KEPT[key])
    out = _members(recipe)
    with _KEPT_LOCK:
        _KEPT[key] = list(out)
        while len(_KEPT) > 64:
            _KEPT.popitem(last=False)
    return out


def first_day(recipe):
    """The session of the candle after the last one the group was chosen from - its line is 100 at that candle's OPEN, where the
    bought-and-held basket is bought;
    None while no session has followed it."""
    held = dq._load_full()["dates"]
    k = bisect.bisect_right(held, chosen_on(recipe))
    return held[k] if k < len(held) else None


def _members(recipe):
    r = check(recipe)
    if r["kind"] == "rank":
        return [t for t, _v in ranking(r["set"], r["as_of"], r["measure"], r["window"], r.get("cw"), r.get("res"), r.get("cwres"))[int(r["lo"]) - 1:int(r["hi"])]]
    with dq.as_of(chosen_on(r)) as ds:
        H = len(ds["dates"]) - 1
        if r["kind"] == "cluster":
            import comove as cm
            S = cm.Struct(r["set"], dq.FLOOR, r["res"], r["window"], int(r["as_of"]) * 1_000_000)   # the structure the pane showed: its set over its window of its candles ending at the recipe's moment, in the world as it stood then
            nd = _node(cm.world_tree(S)["root"], r["node"])
            if nd is None:
                raise ValueError("no cluster %r in the %s clustering over %s of %s candles ending %s" % (r["node"], r["set"], r["window"], r["res"], XT.wall(S.b)))
            return list(nd.get("atoms") or []) if r["own"] else cm._wt_members(nd)[nd["id"]]
        out = []
        for m in ds["recs"]:
            if m.get("sector") == r["name"] and m["first"] <= H <= m["last"] and dq.umask(ds, m, r["set"], dq.FLOOR)[H - m["first"]]:
                out.append(m["t"])
        return out


def born(recipe):
    """THE MOMENT THE GROUP EXISTS (nanoseconds): the moment it is chosen - its recipe's own (the page names the end of the trading day
    it shows: when that day's 1-day candle is known) - its members from what had ended by then (chosen_on). Never a date's close."""
    return check(recipe)["as_of"] * 1_000_000


def _selftest():
    """A constructed dataset (no file): five names over six sessions - the ranking, a sector, born, and the world they are computed
    in: a name listed after the date is never among them, a later price never moves the ranking."""
    import numpy as np
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    import exchange_time as XT
    import world as _world
    F = ["px", "o", "h", "l", "vol", "vw"]
    cal_ = XT.Calendar.xnys()
    dates = cal_.dates[cal_.index("2025-01-02"):cal_.index("2025-01-02") + 6]          # six sessions: 01-02, 01-03, 01-06, 01-07, 01-08, 01-10
    spans = XT.stretches(cal_, [(d, d) for d in dates])
    starts = np.array([x for x, _e in spans], dtype=np.int64); ends = np.array([e for _x, e in spans], dtype=np.int64)
    px = {"A": [10, 11, 12, 13, 14, 99], "B": [10, 10, 10, 10, 10, 10], "C": [10, 9, 8, 7, 6, 99], "D": [10, 12, 14, 16, 18, 1], "E": [None, None, None, None, 30, 60]}
    cube = np.full((len(px), 6, len(_world.FIELDS)), np.nan)
    recs = []
    for row, (t, col) in enumerate(px.items()):
        first = next(k for k, v in enumerate(col) if v is not None)
        for k, v in enumerate(col):
            if v is not None:
                cube[row, k, :] = float(v)
        recs.append({"t": t, "row": row, "first": first, "last": 5, "split_moments": [], "stretches": [[t, int(starts[first]), int(ends[5])]],
                     "sp": [[int(starts[first]), int(ends[5])]], "earn": [], "sector": "Tech" if t in "AD" else "Energy", "kind": "stock", "type": "CS"})
    mx = {"cube": cube, "starts": starts, "ends": ends, "row": {m["t"]: m["row"] for m in recs}, "ids": [m["t"] for m in recs]}
    full = {"mtime": 1.0, "dates": dates, "ends": ends, "matrix": mx, "fields": F, "recs": recs, "by_t": {m["t"]: m for m in recs}, "coverage": {}}
    real = dq._load_full
    import derivations as dv
    real_compute = dv.compute
    try:
        dq._load_full = lambda: full

        def fake_compute(name, kind, floor, res, a0, b0, job=None, cw=None, eth="0", cwres=None):     # the 3-session return as of b0, read through the world it runs in
            import numpy as np
            ds = dq._load()
            i = int(np.searchsorted(ds["matrix"]["starts"], b0, side="left")) - 1       # the last slot begun before the moment
            out = {}
            for m in ds["recs"]:
                a = dq.series(ds, m, "px")
                j = i - m["first"]
                out[m["t"]] = float(a[j] / a[j - 3] - 1) if 3 <= j < len(a) else None
            return out
        dv.compute = fake_compute
        E = lambda d: XT.stretch(cal_, d, d)[1] // 1_000_000                 # the end of a trading day, epoch ms: the moment its 1-day candle is known
        R = {"kind": "rank", "set": "sp500", "as_of": E(dates[4]), "measure": "return", "window": "3D", "res": "1D", "lo": 1, "hi": 2}
        names = lambda *a: [t for t, _v in ranking(*a)]
        chk("a ranked basket as of a close: D (12 -> 18, +50%) then A (11 -> 14, +27%) - the next session's prices (A to 99, D to 1) and E's later listing never reach it",
            members(R) == ["D", "A"] and names("sp500", E(dates[4]), "return", "3D") == ["D", "A", "B", "C"]
            and abs(ranking("sp500", E(dates[4]), "return", "3D")[0][1] - 0.5) < 1e-9, ranking("sp500", E(dates[4]), "return", "3D"))
        chk("...the same recipe a session later sees that session: C (8 -> 99) and A (12 -> 99) first, D (14 -> 1) last", members(dict(R, as_of=E(dates[5]))) == ["C", "A"]
            and names("sp500", E(dates[5]), "return", "3D") == ["C", "A", "B", "D"], members(dict(R, as_of=E(dates[5]))))
        S = {"kind": "sector", "set": "sp500", "as_of": E(dates[1]), "name": "Energy"}
        chk("a sector as of a day: the universe's members of that sector on it (E, listed on 2025-01-06, absent before it)", members(S) == ["B", "C"] and members(dict(S, as_of=E(dates[4]))) == ["B", "C", "E"], members(S))
        at_close = XT.et(dates[5], "16:00") // 1_000_000
        chk("CHOSEN FROM WHAT HAD ENDED: at 2025-01-07's close its 1-day candle is not known yet - the group is chosen from 2025-01-06; from that day's end on, from 2025-01-07 (a moment past the data names its last day)",
            chosen_on(dict(R, as_of=at_close)) == dates[4] and chosen_on(dict(R, as_of=E(dates[5]))) == dates[5] and chosen_on(dict(R, as_of=E("2025-01-14"))) == dates[5],
            (chosen_on(dict(R, as_of=at_close)), chosen_on(dict(R, as_of=E(dates[5])))))
        chk("born: the group exists from the moment it is chosen - its recipe's, never the close of a date",
            born(dict(R, as_of=at_close)) == at_close * 1_000_000 and born(dict(R, as_of=E(dates[4]))) == E(dates[4]) * 1_000_000)
        chk("first_day: the session of the candle after the last one it was chosen from (it is bought at that candle's open)", first_day(dict(R, as_of=E(dates[1]))) == dates[dates.index("2025-01-03") + 1] and first_day(dict(R, as_of=E(dates[5]))) is None)
        bad_at = False
        try:
            check(dict(R, as_of="2025-01-06"))
        except ValueError:
            bad_at = True
        chk("a recipe naming a date instead of a moment is refused", bad_at)
        bad = []
        for r_ in ({"kind": "rank"}, {"kind": "basket"}, dict(R, lo=0), dict(R, window=21), dict(R, res="daily")):
            try:
                check(r_)
                bad.append(r_)
            except ValueError:
                pass
        chk("a recipe incomplete or unknown is refused, never filled in", not bad and decode(encode(R)) == R, bad)
    finally:
        dq._load_full = real
        dv.compute = real_compute
        dq._WORLDS.clear()
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
