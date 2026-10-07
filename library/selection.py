"""THE SELECTION LAYER (2026-10-08: model the world, then make wrong impossible): a group of names a strategy trades -
a ranked basket, a co-move cluster, a GICS sector - is a FACT born at a date's close: the top names by a measure, a node of the
clustering, a sector's members, each of the universe as it stood then. It enters as its RECIPE and is computed here inside
dataset_query.as_of(its date): nothing after that close can reach it - not checked, impossible. The page names the recipe; it never
hands over a list of names.

  rank     {"kind": "rank", "set", "as_of", "measure", "window", "lo", "hi"[, "cw"]}  - the names in the universe ON the
           close that have the measure there, highest first (ties in the dataset's record order), ranks lo..hi (1-based, inclusive); "cw" = the
           crowd window of the measure that has one (rscrowd)
  cluster  {"kind": "cluster", "set", "as_of", "window", "node", "own"}  - the co-move tree over the `window` sessions
           ending at the close; node = its id there; own = the node's own atoms (the "all clusters" box), else its whole membership
  sector   {"kind": "sector", "set", "as_of", "name"}  - the universe's members on the close whose sector is `name`
  The universe is `set` with the dataset's one dollar-volume floor (dataset_query.FLOOR) - nobody chooses it, so no recipe names it.

  members(recipe) -> [tickers]      born(recipe) -> the session whose close gives the group its existence
  ranking(set, as_of, measure, window, cw) -> [(name, value)] for every name with the measure on the close, highest first (the
  treemap's ranked baskets are cut from this one list, its tiles sized by these values)

Run: python selection.py (rigs on a constructed dataset; --real checks against the treemap's own derivations)."""
import base64
import json
import math
import sys
import threading
from collections import OrderedDict

import dataset_query as dq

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
    need = {"rank": ("set", "as_of", "measure", "window", "lo", "hi"), "cluster": ("set", "as_of", "window", "node", "own"),
            "sector": ("set", "as_of", "name")}[r["kind"]]
    missing = [k for k in need if r.get(k) is None]
    if missing:
        raise ValueError("a %s recipe names %s: %r" % (r["kind"], ", ".join(missing), r))
    if r["kind"] == "rank" and not (1 <= int(r["lo"]) <= int(r["hi"])):
        raise ValueError("ranks run 1 ..: %r" % r)
    return r


def _num(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))


def ranking(set_kind, as_of, measure, window, cw=None):
    """[(name, value)] for every name in the universe ON `as_of`'s close with `measure` there, highest first - computed in the world as
    of that close. In
    the universe on the day, not merely once in the window (2026-10-08: a name delisted two months before - Genesis Healthcare, last traded
    2021-03-25 - still had a beta over the part of the window it traded, and ranked #3 on 2021-05-26)."""
    import derivations as dv
    if measure == "cmw":
        raise ValueError("co-move weight is the ego frame's share, not a measure of the universe: nothing to rank by")
    with dq.as_of(as_of) as ds:
        H = len(ds["dates"]) - 1
        vals = dv.compute(measure, set_kind, dq.FLOOR, H, int(window), cw=cw)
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
    """The group's names, computed from its recipe in the world as of its date's close (kept per recipe and dataset)."""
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
    """The first session after the group's birth - its line is 100 at that close, where the bought-and-held basket is bought; None while
    no session has followed it."""
    b = born(recipe)
    dates = dq._load_full()["dates"]
    import bisect
    k = bisect.bisect_right(dates, b)
    return dates[k] if k < len(dates) else None


def _members(recipe):
    r = check(recipe)
    if r["kind"] == "rank":
        return [t for t, _v in ranking(r["set"], r["as_of"], r["measure"], r["window"], r.get("cw"))[int(r["lo"]) - 1:int(r["hi"])]]
    with dq.as_of(r["as_of"]) as ds:
        H = len(ds["dates"]) - 1
        if r["kind"] == "cluster":
            import comove as cm
            import strategy as eng
            U = eng.universe(r["set"], dq.FLOOR)
            nd = _node(cm.world_tree(U, H - int(r["window"]) + 1, H)["root"], r["node"])
            if nd is None:
                raise ValueError("no cluster %r in the %s clustering of the %d sessions to %s" % (r["node"], r["set"], int(r["window"]), ds["dates"][H]))
            return list(nd.get("atoms") or []) if r["own"] else cm._wt_members(nd)[nd["id"]]
        out = []
        for m in ds["recs"]:
            if m.get("sector") == r["name"] and m["first"] <= H <= m["last"] and dq.umask(ds, m, r["set"], dq.FLOOR)[H - m["first"]]:
                out.append(m["t"])
        return out


def born(recipe):
    """The session whose close gives the group its existence: the last session on or before its date."""
    with dq.as_of(check(recipe)["as_of"]) as ds:
        return ds["dates"][-1]


def _selftest():
    """A constructed dataset (no file): five names over six sessions - the ranking, a sector, born, and the world they are computed
    in: a name listed after the date is never among them, a later price never moves the ranking."""
    import numpy as np
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    F = ["px", "o", "h", "l", "vol", "vw"]
    sc = {f: 1_000_000 for f in F}
    dates = ["2025-01-0%d" % k for k in range(2, 8)]
    px = {"A": [10, 11, 12, 13, 14, 99], "B": [10, 10, 10, 10, 10, 10], "C": [10, 9, 8, 7, 6, 99], "D": [10, 12, 14, 16, 18, 1], "E": [None, None, None, None, 30, 60]}
    recs, buf = [], bytearray()
    for t, col in px.items():
        first = next(k for k, v in enumerate(col) if v is not None)
        m = {"t": t, "first": first, "last": 5, "splits": [], "sector": "Tech" if t in "AD" else "Energy", "kind": "stock", "type": "CS", "off": {}}
        for f in F:
            cells = [int(v * 1_000_000) for v in col[first:]]
            m["off"][f] = [len(buf), len(cells)]
            buf += np.array(cells, dtype="<i8").tobytes()
        m["off"]["in_sp"] = [len(buf), 6 - first]
        buf += bytes([1] * (6 - first))
        recs.append(m)
    full = {"mtime": 1.0, "dates": dates, "buf": bytes(buf), "cell": np.dtype("<i8"), "scales": sc, "null": -2 ** 63, "fields": F,
            "recs": recs, "by_t": {m["t"]: m for m in recs}, "coverage": {}}
    real = dq._load_full
    import derivations as dv
    real_compute = dv.compute
    try:
        dq._load_full = lambda: full

        def fake_compute(name, kind, floor, i, w, job=None, cw=None):     # the 3-session return at i, read through the world it runs in
            ds = dq._load()
            out = {}
            for m in ds["recs"]:
                a = dq.series(ds, m, "px")
                j = i - m["first"]
                out[m["t"]] = float(a[j] / a[j - 3] - 1) if 3 <= j < len(a) else None
            return out
        dv.compute = fake_compute
        R = {"kind": "rank", "set": "sp500", "as_of": "2025-01-06", "measure": "return", "window": 3, "lo": 1, "hi": 2}
        names = lambda *a: [t for t, _v in ranking(*a)]
        chk("a ranked basket as of a close: D (12 -> 18, +50%) then A (11 -> 14, +27%) - the next session's prices (A to 99, D to 1) and E's later listing never reach it",
            members(R) == ["D", "A"] and names("sp500", "2025-01-06", "return", 3) == ["D", "A", "B", "C"]
            and abs(ranking("sp500", "2025-01-06", "return", 3)[0][1] - 0.5) < 1e-9, ranking("sp500", "2025-01-06", "return", 3))
        chk("...the same recipe a session later sees that session: C (8 -> 99) and A (12 -> 99) first, D (14 -> 1) last", members(dict(R, as_of="2025-01-07")) == ["C", "A"]
            and names("sp500", "2025-01-07", "return", 3) == ["C", "A", "B", "D"], members(dict(R, as_of="2025-01-07")))
        S = {"kind": "sector", "set": "sp500", "as_of": "2025-01-03", "name": "Energy"}
        chk("a sector as of a close: the universe's members of that sector on it (E, listed on 2025-01-06, absent before it)", members(S) == ["B", "C"] and members(dict(S, as_of="2025-01-06")) == ["B", "C", "E"], members(S))
        chk("born: the session whose close gives the group its existence (a weekend date names the Friday before)", born(dict(R, as_of="2025-01-06")) == "2025-01-06" and born(dict(R, as_of="2025-01-09")) == "2025-01-07")
        bad = []
        for r_ in ({"kind": "rank"}, {"kind": "basket"}, dict(R, lo=0)):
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
