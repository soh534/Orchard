"""THE SELECTION LAYER (model the world, then make wrong impossible): a group of names a strategy trades -
a ranked basket, a co-move cluster, a GICS sector - is a FACT born at a moment: the top names by a measure, a node of the clustering, a
sector's members, each of the universe as it stood then. It enters as its RECIPE and is computed here inside the world as of the
moment it is chosen from (dataset_query.world_at, the world as known then, handed down as a value): nothing after that moment can reach it - not checked, impossible. The page names
the recipe; it never hands over a list of names. EVERYTHING IS A POINT IN TIME AND ONE RULE AT EVERY SIZE: the recipe names a MOMENT (`as_of`, epoch ms) and a CANDLE SIZE (`res`, the candles it is chosen from); the
group is chosen from the candles of that size ENDED by the moment (a candle is known once it has ended - chosen), it exists from that
moment (born - never stamped at a close), and it is bought at the open of the first candle of that size beginning at or after it (bought).

  rank     {"kind": "rank", "set", "as_of", "measure", "window", "res", "lo", "hi"[, "cw", "cwres"]}  - the names in the universe at the
           moment that have the measure there, highest first (ties in the dataset's record order), ranks lo..hi (1-based, inclusive);
           "cw" = the crowd window of the measure that has one (rscrowd)
  cluster  {"kind": "cluster", "set", "as_of", "window", "res", "node", "own"}  - the co-move tree over the `window` (a size: the
           calendar's unit back from the moment) of `res` candles ending at the moment; node = its id there; own = the node's own
           atoms (the "all clusters" box), else its whole membership
  sector   {"kind": "sector", "set", "as_of", "name", "res"}  - the universe's members at the moment whose sector is `name`
  super    {"kind": "super", "set", "as_of", "window", "res", "name"}  - SUPERCLUSTERS (2026-10-28): the set holding `name` at the moment -
           the names never apart from it in the top-level circles of the trees over the `window` of `res` candles at any slot so far
           (groups.py `super`), read at the slot of its size holding the moment
  The universe is `set` with the dataset's one dollar-volume floor (dataset_query.FLOOR) - nobody chooses it, so no recipe names it.

  members(recipe) -> [ids]      chosen(recipe) -> the moment it is chosen at (nanoseconds): the candles as they stand there
  born(recipe) -> the moment it exists (nanoseconds: its recipe's)      bought(recipe) -> the start of the candle it is bought at the open of
  ranking(set, as_of, measure, window, cw, res, cwres) -> [(name, value)] for every name with the measure at the moment, highest first
  (the treemap's ranked baskets are cut from this one list, its tiles sized by these values)

Run: python selection.py (rigs on a constructed dataset)."""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np
import base64
import json
import math
import sys
from memo import Memo

GROUP_SIGN = "\u2300"                            # A GROUP AS AN INSTRUMENT is named by its id behind this sign (the page's group names, a lifelong cluster's key)

import candles as _c
import dataset_query as dq
import exchange_time as XT

KINDS = ("rank", "cluster", "sector", "super", "lineage", "others")   # lineage (2026-10-30, library/lineage.py): a cluster followed through the periods of its cadence - {"kind": "lineage", "set", "as_of", "window", "res", "cadence", "id"}


def packed(obj):
    """THE ONE RECIPE ENCODING (a selection's, a grouping's - groups.py): url-safe base64 of its canonical JSON, no padding."""
    return base64.urlsafe_b64encode(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


def unpacked(b64):
    return json.loads(base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8"))


def decode(b64):
    """A recipe as the page sends it: url-safe base64 of its JSON."""
    return check(unpacked(b64))


def encode(recipe):
    return packed(check(recipe))


def check(r):
    """A recipe whole, or ValueError naming what is missing - never a default filled in. A group's others ({kind: 'others', of: a group's recipe,
    member: one of its members}) are chosen from what their group is chosen from: its set, size and moment read from it, never kept beside it."""
    if isinstance(r, dict) and r.get("kind") == "others":
        if not isinstance(r.get("of"), dict) or r["of"].get("kind") == "others" or not isinstance(r.get("member"), str) or not r["member"]:
            raise ValueError("a group's others are a group's recipe (of) less one of its members (member): %r" % (r,))
        of = check(r["of"])
        return dict(r, set=of.get("set"), res=of["res"], as_of=of["as_of"])
    if not isinstance(r, dict) or r.get("kind") not in KINDS:
        raise ValueError("a group's recipe is one of %s: %r" % (", ".join(KINDS), r))
    need = {"rank": ("set", "as_of", "measure", "window", "res", "lo", "hi"), "cluster": ("set", "as_of", "window", "res", "node", "own"),
            "sector": ("set", "as_of", "name", "res"), "super": ("set", "as_of", "window", "res", "name"), "lineage": ("set", "as_of", "window", "res", "cadence", "id")}[r["kind"]]
    missing = [k for k in need if r.get(k) is None]
    if missing:
        raise ValueError("a %s recipe names %s: %r" % (r["kind"], ", ".join(missing), r))
    if r["kind"] == "rank" and not (1 <= int(r["lo"]) <= int(r["hi"])):
        raise ValueError("ranks run 1 ..: %r" % r)
    if r["kind"] == "lineage":
        XT.size_of(str(r["cadence"]))                                      # the cadence: a candle size, or refused naming it
    if r["kind"] in ("rank", "cluster", "super", "lineage"):
        try:
            if str(r["window"]) != "all" and (not str(r["window"]).isdigit() or int(r["window"]) < 1):   # the window is a count of candles of the recipe's size (2026-10-14; a recipe saved with a size is refused: make it again), or all - every candle known at the moment (2026-10-30)
                raise ValueError("count")
            XT.size_of(str(r["res"]))                                      # make it again)
        except ValueError:
            raise ValueError("a %s recipe's window is a count of candles of its size (21, 126 ..) and its size a candle size: window %r, res %r" % (r["kind"], r["window"], r.get("res")))
    try:
        XT.size_of(str(r["res"]))                                          # the candles the group is chosen from: the measure's or the clustering's, a sector's the pane's
    except ValueError:
        raise ValueError("a %s recipe's res is a candle size (1D, 15m ..): %r" % (r["kind"], r["res"]))
    if isinstance(r["as_of"], bool) or not isinstance(r["as_of"], int):
        raise ValueError("a recipe's as_of is a moment (epoch milliseconds): %r" % (r["as_of"],))
    return r


def chosen(recipe):
    """THE MOMENT A RECIPE IS CHOSEN AT (nanoseconds) - its own: the candles it is chosen from are the candles of its size as they stand at
    that moment (the one rule, 2026-10-15: the candle holding the moment built as it stands there, as every pane shows it; before it, the
    recipe was chosen to the last candle ended by its moment, so a List at the live edge read a session behind its tiles)."""
    r = check(recipe)
    return int(r["as_of"]) * 1_000_000


def bought(recipe):
    """THE START OF THE CANDLE THE GROUP IS BOUGHT AT THE OPEN OF (nanoseconds): the first candle of its size beginning at or after its
    moment, whatever candle the basket was built from (a candle under way at the
    moment has opened already). It may lie ahead of the clock: nothing is bought yet."""
    r = check(recipe)
    got = XT.begun_from(XT.Calendar.xnys(), int(r["as_of"]) * 1_000_000, str(r["res"]), _c.SESSION)
    if got is None:
        raise ValueError("no candle of %s begins at or after %s" % (XT.words(str(r["res"])), XT.wall(int(r["as_of"]) * 1_000_000)))
    return int(got[0])


def born(recipe):
    """THE MOMENT THE GROUP EXISTS (nanoseconds): the moment it is chosen - its recipe's own (the page names the end of the trading day
    it shows: when that day's candle is known) - its members from what had ended by then (chosen). Never a date's close."""
    r = check(recipe)
    if r["kind"] == "others":                                         # a group's others exist when their group does
        return born(r["of"])
    if r["kind"] == "lineage":                                        # a lineage exists from its first birth (2026-10-30): its line is 100 there
        import lineage as _ln
        return _ln.first_birth(r)
    return r["as_of"] * 1_000_000


def _num(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))


def ranking(set_kind, as_of, measure, window, cw=None, res=None, cwres=None):
    """[(name, value)] for every name in the universe at the last candle of `res` ended by the moment `as_of` (epoch ms) with `measure`
    there, highest first - computed in the world as of that candle's end. In the universe then, not merely once in the window (2026-10-08:
    a name delisted two months before - Genesis Healthcare, last traded 2021-03-25 - still had a beta over the part of the window it
    traded, and ranked #3 on 2021-05-26)."""
    return ranked(set_kind, as_of, measure, window, cw, res, cwres)["order"]


def ranked(set_kind, as_of, measure, window, cw=None, res=None, cwres=None):
    """THE RANKING AND ITS READING: {"order": ranking's list, "why": {each name of the universe then that the measure gives no value, the
    reading's reason}} - a name left out of the order says why (facts.reading refuses a name without one)."""
    import derivations as dv
    import world as _world
    if measure == "cmw":
        raise ValueError("co-move weight is the ego frame's share, not a measure of the universe: nothing to rank by")
    res = res or dq.SIZE
    b = chosen({"kind": "rank", "set": set_kind, "as_of": int(as_of), "measure": measure, "window": window, "res": res, "lo": 1, "hi": 1})
    ds = dq.world_at(b)                                               # THE WORLD AS KNOWN AT THE RECIPE'S MOMENT, a value handed to everything below (2026-10-26)
    if True:
        a = XT.back(XT.Calendar.xnys(), b, int(window), res or dq.SIZE)   # the recipe's window: its count of candles of its size ending at the moment
        rd = dv.compute(measure, set_kind, dq.FLOOR, res, a, b, cw=cw, cwres=cwres, ds=ds)
        vals = {t: (v.get("v") if isinstance(v, dict) else v) for t, v in rd["values"].items()}
        inside = _world.members_of(ds, set_kind, dq.FLOOR)[:, len(ds["ends"]) - 1]   # in the universe at the world's last kept candle (the membership is laid over the whole matrix's slots; a world as of a moment reaches its own last)
        them = [m["t"] for i, m in enumerate(ds["recs"]) if inside[i]]
        import facts as _fx
        mine = _fx.reading({t: (vals[t] if _num(vals.get(t)) else None) for t in them}, {t: rd["why"][t] for t in them if not _num(vals.get(t)) and t in rd["why"]})   # every name of the universe then left unranked carries the reading's reason
        order = [t for t in them if mine["values"][t] is not None]
        order.sort(key=lambda t: -vals[t])                 # stable: ties keep the dataset's record order
        return {"order": [(t, float(vals[t])) for t in order], "why": mine["why"]}


def _node(nd, nid):
    if nd.get("id") == nid:
        return nd
    for c in nd.get("children") or []:
        hit = _node(c, nid)
        if hit is not None:
            return hit
    return None


_KEPT = Memo(64)                                   # (recipe, dataset mtime) -> its members: a chart asks for its group several times (memo.py: the request threads share it)


_MEMBER_AT = {}


def member_at(kind, name, t):
    """IS `name` IN THE UNIVERSE `kind` AT THE MOMENT t (2026-10-20, a strategy's universe)? The world's membership per kept trading day
    (world.members_of - the index's members that day, the dollar-volume floor as it stood) read at the kept day holding t; a moment past
    the kept days (the session under way) reads the last kept day's. A name the world does not know is in no universe."""
    import numpy as np
    import world as _world
    ds = dq._load()
    mx = ds["matrix"]
    key = (kind, ds["mtime"])
    hit = _MEMBER_AT.get(key)
    if hit is None:
        rows = {m["t"]: i for i, m in enumerate(ds["recs"])}
        hit = (rows, _world.members_of(ds, kind, dq.FLOOR))
        _MEMBER_AT.clear()
        _MEMBER_AT[key] = hit
    rows, member = hit
    i = rows.get(name)
    if i is None:
        return False
    j = min(int(np.searchsorted(mx["ends"], int(t) - 1, side="right")), len(mx["ends"]) - 1)
    return bool(member[i, j])


def universe_names(u):
    """The names a universe holds over the run: a list's (those the world knows), the lifelong clusters' instruments, or every name in the universe on any kept trading day."""
    import world as _world
    ds = dq._load()
    if "list" in u:
        return [t for t in dict.fromkeys(dq.own_id(x, ds) for x in u["list"]) if t is not None]   # A KEPT LIST'S DOOR: each named security under its record's id (dataset_query.own_id), once - one security, one instrument, whichever id the list was saved with
    if "lineages" in u:                                               # the lifelong clusters: every lineage that ever lived, each an instrument (lineage.Instruments)
        import lineage as _ln
        return [_ln.KEY + lid for lid in _ln.table(_ln.check(u["lineages"]))["born"]]
    member = _world.members_of(ds, u["kind"], dq.FLOOR)
    return [ds["recs"][i]["t"] for i in np.flatnonzero(np.asarray(member).any(axis=1)).tolist()]   # every record's membership read at once: a call per record was 13,000 of them, a fifth of a pairs mix's run


def members(recipe):
    """The group's names, computed from its recipe in the world as of the moment it is chosen from (kept per recipe and dataset)."""
    key = (encode(recipe), dq._load_full()["mtime"])
    hit = _KEPT.get(key)
    if hit is not None:
        return list(hit)
    out = _members(recipe)
    _KEPT.put(key, tuple(out))                         # kept as it was made: a caller's list is its own
    return out


def _members(recipe):
    import world as _world
    r = check(recipe)
    if r["kind"] == "others":                                         # A GROUP'S OTHERS: its members less the one
        mem = members(r["of"])
        if r["member"] not in mem:
            raise ValueError("%s is no member of the group" % r["member"])
        return [t for t in mem if t != r["member"]]
    if r["kind"] == "lineage":                                        # THE LINEAGE'S MEMBERS AT ITS MOMENT (2026-10-30): the period in force then
        import lineage as _ln
        return _ln.members_at(r)
    if r["kind"] == "rank":
        return [t for t, _v in ranking(r["set"], r["as_of"], r["measure"], r["window"], r.get("cw"), r.get("res"), r.get("cwres"))[int(r["lo"]) - 1:int(r["hi"])]]
    if r["kind"] == "super":                                          # SUPERCLUSTERS (2026-10-28): the set holding the name, as the running refinement of the trees stands at the slot of its size holding the moment (the candle as it stands there: chosen); every tree inside is built in the world as known at its own end
        import numpy as np
        import groups as _g
        G = _g.table({"g": "super", "set": r["set"], "window": r["window"] if str(r["window"]) == "all" else int(r["window"]), "res": str(r["res"])}, str(r["res"]))   # every window, all history too
        j = int(np.searchsorted(G["starts"], chosen(r), side="left")) - 1    # the last slot BEGUN BEFORE the moment (group_line.Path's b0): a moment at a slot's start reads the slot ended there, never the one with nothing in it yet
        mem = _g.members_at(G, r["name"], j) if j >= 0 else []
        if not mem:
            raise ValueError("%s is in no supercluster of %s over %s x %s at %s" % (r["name"], r["set"], r["window"], XT.words(str(r["res"])), XT.wall(chosen(r))))
        return mem
    ds = dq.world_at(chosen(r))                                       # THE WORLD AS KNOWN AT THE RECIPE'S MOMENT, a value (2026-10-26); a cluster's structure derives the same world from the same moment
    if True:
        if r["kind"] == "cluster":
            import comove as cm
            S = cm.Struct(r["set"], dq.FLOOR, r["res"], r["window"], int(r["as_of"]) * 1_000_000)   # the structure the pane showed: its set over its window of its candles ending at the recipe's moment, in the world as it stood then
            tree = cm.world_tree(S)
            if r.get("tree") is not None and tree.get("key") != r["tree"]:   # A CIRCLE IS (ITS TREE'S KEY, A NODE ID): a node id means nothing outside the tree it was cut in; the key is the hash of the tree's inputs, so another key is another tree
                raise ValueError("the box's clustering is not the clustering this moment's world gives (the tree's key moved: the world's facts changed under the page) - reload the page")
            nd = _node(tree["root"], r["node"])
            if nd is None:
                raise ValueError("no cluster %r in the %s clustering over %s of %s candles ending %s" % (r["node"], r["set"], r["window"], r["res"], XT.wall(S.b)))
            own, whole = cm.held(S)[nd["id"]]   # THE NAMES THE CIRCLE HOLDS AT ITS MOMENT (comove.circle_names): what its box draws, never a name that left the set
            mem = own if r["own"] else whole
            if not mem:
                raise ValueError("no name of the cluster %r is in the %s set at %s" % (r["node"], r["set"], XT.wall(S.b)))
            return mem
        inside = _world.members_of(ds, r["set"], dq.FLOOR)[:, len(ds["ends"]) - 1]
        return [m["t"] for i, m in enumerate(ds["recs"]) if inside[i] and m.get("sector") == r["name"]]


def _selftest():
    """A constructed dataset (no file): five names over six sessions - the ranking, a sector, chosen / bought / born as moments, and the
    world they are computed in: a name listed after the moment is never among them, a later price never moves the ranking."""
    import numpy as np
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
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
    for m_ in recs:
        m_.update(dq._names(m_["stretches"], m_["split_moments"]))              # a record carries its labels and splits as dates, made once - the world's own shape (dataset_query._record)
    mx = {"cube": cube, "starts": starts, "ends": ends, "row": {m["t"]: m["row"] for m in recs}, "ids": [m["t"] for m in recs], "size": "1D", "cut": False}
    full = {"mtime": 1.0, "dates": dates, "ends": ends, "matrix": mx, "fields": F, "recs": recs, "by_t": {m["t"]: m for m in recs}, "coverage": {}}
    real = dq._load_full
    import derivations as dv
    real_compute = dv.compute
    try:
        dq._load_full = lambda: full

        def fake_compute(name, kind, floor, res, a0, b0, job=None, cw=None, eth="0", cwres=None, *, ds):     # the 3-session return as of b0, read in the world handed in (2026-10-26: the world is a value)
            i = int(np.searchsorted(ds["matrix"]["starts"], b0, side="left")) - 1       # the last slot begun before the moment
            out = {}
            for m in ds["recs"]:
                a = dq.series(ds, m, "px")
                j = i - m["first"]
                out[m["t"]] = float(a[j] / a[j - 3] - 1) if 3 <= j < len(a) else None
            import facts as _fx
            return _fx.reading(out, {t: "fewer than 3 candles before the moment" for t, v in out.items() if v is None})
        dv.compute = fake_compute
        E = lambda d: XT.stretch(cal_, d, d)[1] // 1_000_000                 # the end of a trading day, epoch ms: the moment its candle is known
        R = {"kind": "rank", "set": "sp500", "as_of": E(dates[4]), "measure": "return", "window": 3, "res": "1D", "lo": 1, "hi": 2}
        names = lambda *a: [t for t, _v in ranking(*a)]
        chk("a ranked basket as of a day's end: D (12 -> 18, +50%) then A (11 -> 14, +27%) - the next session's prices (A to 99, D to 1) and E's later listing never reach it",
            members(R) == ["D", "A"] and names("sp500", E(dates[4]), "return", 3) == ["D", "A", "B", "C"]
            and abs(ranking("sp500", E(dates[4]), "return", 3)[0][1] - 0.5) < 1e-9, ranking("sp500", E(dates[4]), "return", 3))
        chk("...the same recipe a session later sees that session: C (8 -> 99) and A (12 -> 99) first, D (14 -> 1) last", members(dict(R, as_of=E(dates[5]))) == ["C", "A"]
            and names("sp500", E(dates[5]), "return", 3) == ["C", "A", "B", "D"], members(dict(R, as_of=E(dates[5]))))
        S = {"kind": "sector", "set": "sp500", "as_of": E(dates[1]), "name": "Energy", "res": "1D"}
        chk("a sector as of a moment: the universe's members of that sector then (E, listed on 2025-01-06, absent before it)", members(S) == ["B", "C"] and members(dict(S, as_of=E(dates[4]))) == ["B", "C", "E"], members(S))
        said = {}
        for d in dates:                                                      # the names ranked and those left out with a reason, beside the members the page is served at the same moment
            rk = ranked("sp500", E(d), "return", 3)
            said[d] = (sorted([t for t, _v in rk["order"]] + list(rk["why"])), sorted(json.loads(dq.members("sp500", dq.FLOOR, E(d) * 1_000_000, ds=full))["names"]))
        chk("THE RANKING AND THE MAP HOLD ONE SET AT A DAY'S END: every name ranked or left out with a reason is a member the page is served there, and no other - 01-07 ends at the moment 01-08 starts, the day E joins, and neither holds E",
            all(a == b for a, b in said.values()) and int(ends[3]) == int(starts[4]) and "E" not in said[dates[3]][0] and "E" in said[dates[4]][0], said)
        at_close = XT.et(dates[5], "16:00") // 1_000_000
        chk("CHOSEN AT ITS OWN MOMENT (2026-10-15): at 2025-01-10's close, inside its candle, the recipe is chosen there - from the candle as it stands; at a candle's end, there; past the data, at the moment named",
            chosen(dict(R, as_of=at_close)) == at_close * 1_000_000 and chosen(dict(R, as_of=E(dates[5]))) == E(dates[5]) * 1_000_000 and chosen(dict(R, as_of=E("2025-01-14"))) == E("2025-01-14") * 1_000_000,
            (XT.wall(chosen(dict(R, as_of=at_close))), XT.wall(chosen(dict(R, as_of=E(dates[5]))))))
        chk("born: the group exists from the moment it is chosen - its recipe's, never the close of a date",
            born(dict(R, as_of=at_close)) == at_close * 1_000_000 and born(dict(R, as_of=E(dates[4]))) == E(dates[4]) * 1_000_000)
        chk("bought: the start of the first candle beginning at or after the moment - at 01-03's end the candle of 01-06; at 01-10's close (inside its candle) the next trading day's, 01-13",
            bought(dict(R, as_of=E(dates[1]))) == int(starts[2]) and bought(dict(R, as_of=at_close)) == XT.stretch(cal_, "2025-01-13", "2025-01-13")[0],
            (XT.wall(bought(dict(R, as_of=E(dates[1])))), XT.wall(bought(dict(R, as_of=at_close)))))
        R15 = dict(R, res="15m", as_of=XT.et(dates[2], "10:07") // 1_000_000)
        chk("at another size the same rule: a recipe of quarter-hour candles at 10:07 is chosen there (the 10:00 candle as it stands) and bought at the open of the one beginning 10:15",
            chosen(R15) == XT.et(dates[2], "10:07") and bought(R15) == XT.et(dates[2], "10:15"), (XT.wall(chosen(R15)), XT.wall(bought(R15))))
        bad_at = False
        try:
            check(dict(R, as_of="2025-01-06"))
        except ValueError:
            bad_at = True
        chk("a recipe naming a date instead of a moment is refused", bad_at)
        bad = []
        for r_ in ({"kind": "rank"}, {"kind": "basket"}, dict(R, lo=0), dict(R, window="21D"), dict(R, window=0), dict(R, res="daily"), {"kind": "sector", "set": "sp500", "as_of": 1, "name": "x"}):
            try:
                check(r_)
                bad.append(r_)
            except ValueError:
                pass
        chk("a recipe incomplete or unknown is refused, never filled in (a sector names its candle size too)", not bad and decode(encode(R)) == R, bad)
        # SUPERCLUSTERS (2026-10-28): the recipe read through a hand table - A and B one set through slot 4, none at slot 5; C in no set
        import groups as _g
        table_was = _g.table
        try:
            G6 = {"ids": ["A", "B", "C"], "row": {"A": 0, "B": 1, "C": 2}, "starts": starts, "ends": ends, "group": np.array([[0, 0, 0, 0, 0, -1], [0, 0, 0, 0, 0, -1], [-1] * 6], dtype=np.int32), "count": [1, 1, 1, 1, 1, 0], "parent": [[-1]] * 5 + [[]], "_held": {}}
            _g.table = lambda g, size, parts=None: G6
            SU = {"kind": "super", "set": "sp500", "as_of": E(dates[4]), "window": 3, "res": "1D", "name": "A"}

            def refused(fn):
                try:
                    fn()
                    return False
                except ValueError:
                    return True
            chk("a supercluster as of a moment: the set holding the name at the last slot of its size begun before the moment (A with B at 01-08's end, and at the very start of 01-10's slot - the slot ended there, not the one with nothing in it yet); where the set has ended (01-10) or the name is in no set (C), refused saying so; a recipe without its name refused",
                members(SU) == ["A", "B"] and members(dict(SU, as_of=int(starts[5]) // 1_000_000)) == ["A", "B"] and refused(lambda: members(dict(SU, as_of=E(dates[5])))) and refused(lambda: members(dict(SU, name="C"))) and refused(lambda: check({k: v for k, v in SU.items() if k != "name"}))
                and born(SU) == E(dates[4]) * 1_000_000 and bought(SU) == int(starts[5]), (members(SU), XT.wall(bought(SU))))
        finally:
            _g.table = table_was
        # A CLUSTER'S MEMBERS AT A MOMENT HAVE ONE DEFINITION: a cluster recipe over a hand tree whose circle clustered GONE, a name that left
        # the set, and holds a sub-circle of GONE2 alone - its members are comove.circle_names' (own and whole), and a circle none of whose
        # names is in the set is refused
        import comove as _cmr
        hand_t = {"key": "hand", "root": {"id": "r", "atoms": [], "children": [{"id": "r.0", "atoms": ["A", "GONE", "B"], "children": [{"id": "r.0.0", "atoms": ["GONE2"], "children": []}, {"id": "r.0.1", "atoms": ["C", "D"], "children": []}]}]}}
        was_c = (_cmr.Struct, _cmr.world_tree, _cmr.in_the_set)

        class _HandS:
            b = int(starts[4])
        _cmr.Struct = lambda *a_, **k_: _HandS()
        _cmr.world_tree = lambda S_: hand_t
        _cmr.in_the_set = lambda S_: {"A", "B", "C", "D"}
        try:
            CR = {"kind": "cluster", "set": "sp500", "as_of": E(dates[4]), "window": 3, "res": "1D", "node": "r.0", "own": False, "tree": "hand"}
            own_, whole_ = members(dict(CR, own=True)), members(CR)
            want_ = _cmr.circle_names(hand_t, {"A", "B", "C", "D"})["r.0"]
            gone_refused = refused(lambda: members(dict(CR, node="r.0.0")))
        finally:
            _cmr.Struct, _cmr.world_tree, _cmr.in_the_set = was_c
        chk("A CLUSTER RECIPE'S MEMBERS ARE THE NAMES ITS CIRCLE HOLDS AT ITS MOMENT: own A B and whole A B C D, as comove.circle_names reads them - GONE, clustered but out of the set, in neither; a circle holding only a name that left is refused",
            own_ == want_[0] == ["A", "B"] and whole_ == want_[1] == ["A", "B", "C", "D"] and gone_refused, (own_, whole_, gone_refused))
    finally:
        dq._load_full = real
        dv.compute = real_compute
        dq._WORLDS.clear()
    # A LIST'S NAMES ARE ITS SECURITIES UNDER THEIR RECORDS' IDS: a hand world where Beyond's record OSTK@2018-01-02 carried BBBY from 2025-08-29 - a list saved with
    # BBBY@2025-12-01 (an id of a piece of it), the record's own id and an id nobody carried is one name, the record's
    real_load = dq._load
    try:
        recs_w = [{"t": "OSTK@2018-01-02", "labels": [["OSTK", "2018-01-02", "2023-11-03"], ["BBBY", "2025-08-29", "2026-08-14"]]},
                  {"t": "BBBY@2018-01-02", "labels": [["BBBY", "2018-01-02", "2023-05-02"]]}]
        hand_w = {"recs": recs_w, "by_t": {m_["t"]: m_ for m_ in recs_w}}
        dq._load = lambda: hand_w
        got_l = (universe_names({"list": ["BBBY@2025-12-01", "OSTK@2018-01-02", "ZZZ@2020-01-01"]}), universe_names({"list": ["BBBY@2025-12-01", "BBBY@2018-01-02"]}))
    finally:
        dq._load = real_load
    chk("A LIST'S NAMES ARE ITS SECURITIES UNDER THEIR RECORDS' IDS: an id of a piece of a security and the record's own id are one name, the record's; an id nobody carried is none; Bed Bath's BBBY stays its own",
        got_l == (["OSTK@2018-01-02"], ["OSTK@2018-01-02", "BBBY@2018-01-02"]), got_l)
    # THE UNIVERSE'S MEMBERSHIP AT A MOMENT ON THE WORLD ITSELF (2026-10-21, after a NameError the hand table in the engine's rig had hidden):
    # when a world is loaded, a name it holds in the S&P 500 is a member now, a name it does not know is in no universe, the universe's names
    # over the run are many; with no world (a bare checkout) the check is skipped and says so
    try:
        import exchange_time as _XT
        ds_ = dq._load()
        now_ = _XT.now_ns()
        got_m = (member_at("sp500", "AAPL@2018-01-02", now_), member_at("sp500", "NO-SUCH@2018-01-02", now_), len(universe_names({"kind": "sp500"})), universe_names({"list": ["AAPL@2018-01-02", "NO-SUCH@2018-01-02"]}))
        import world as _wo
        by_hand = {k_: [m_["t"] for i_, m_ in enumerate(ds_["recs"]) if _wo.members_of(ds_, k_, dq.FLOOR)[i_].any()] for k_ in ("sp500", "sectorfunds")}
        chk("A UNIVERSE'S NAMES IN ONE READ are the records whose membership holds any kept day, in the world's order - the S&P 500's and the sector funds', each by hand record by record",
            all(universe_names({"kind": k_}) == v_ for k_, v_ in by_hand.items()) and all(by_hand.values()), {k_: len(v_) for k_, v_ in by_hand.items()})
        chk("MEMBERSHIP ON THE WORLD ITSELF: AAPL in the S&P 500 now, an unknown name in no universe, the S&P's names over the run in the hundreds, a list keeps the names the world knows",
            got_m[0] is True and got_m[1] is False and got_m[2] > 400 and got_m[3] == ["AAPL@2018-01-02"], got_m)
    except Exception as e_:
        print("SKIP  membership on the world itself: no world loaded here (%s)" % str(e_)[:80])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
