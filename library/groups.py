"""GROUPS - THE GROUP A NAME BELONGS TO, AT EVERY CANDLE (2026-10-23: a condition's subject is a ticker, the ticker's basket or
the ticker's cluster; the treemap's own controls define a basket or a cluster; basket = the treemap's RANKED BOX, cluster = a
box of the treemap's "all clusters" grouping, a group's series = the group as it stands now, looked back). A GROUPING is the treemap's
grouping without its moment - a recipe, never a list:

  cluster  {"g": "cluster", "set": kind, "window": n, "res": size}  - the co-move tree over the window of n candles of `res` ending at the
           candle's end (its last candle as it stands there - comove.Struct, the structure the pane shows); the name's group = the node
           whose OWN atoms hold it (the "all clusters" box, comove._wt_own); a name among the root's own atoms, or outside the set that
           day, or priced too thinly for the window's gate, has no group
  basket   {"g": "basket", "set": kind, "line": spec, "res": size, "per": N}  - the set's members on the candle's trading day, ordered by
           the line's value at the last candle of `res` ended by the candle's end (facts.table: the line on each member's own candles,
           highest first, ties in the table's order), cut every N names (the treemap's ranked baskets, rankN: the top N one box, the next
           N another, the last taking what is left); a member without a value has no group
  sector   {"g": "sector", "set": kind}  - the set's members on the candle's trading day, by their sector (the world's record)
  The set is one of the treemap's universes (dataset_query.umask); its membership per trading day is the one fact (world.members_of).

  AT EVERY SLOT OF THE CUT at a size: table(grouping, size, parts) -> {ids, row, starts, ends, group (name x slot, int32: the group's
  label at that slot, -1 none), count (slot -> the groups at it)}. A label names a group WITHIN ITS SLOT alone - which names share a group
  there; nothing here says a group at one candle is the same group at the next (the identity question is not asked). The group
  at slot j is chosen from the candles ended by slot j's end - the engine reads slot i-1's group to order candle i, as it reads every fact
  (the door's clock, nothing here bypasses it). A basket's line at a cut finer than its `res` would need each candle of `res` as it stands
  at every slot inside it - not built: refused with the reason.

  tag(grouping) -> '~g<url-safe base64 of its json>' (selection.packed, the one recipe encoding), of_tag(tag) -> grouping; the words
  are the page's (it names the universes once, in its own box)

Run: python groups.py (rigs on matrices built in memory)."""
import sys

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import selection as sel

GROUPINGS = ("cluster", "basket", "sector")
MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix)
TREE = None                                       # rigs only: (ends[j], ids) -> {name: group label} in place of the co-move tree
SECTORS = None                                    # rigs only: {id: sector} in place of the world's records
_TABLES = {}
_KEEP = 8


def check(g):
    if not isinstance(g, dict) or g.get("g") not in GROUPINGS:
        raise ValueError("a grouping is one of %s: %r" % (", ".join(GROUPINGS), g))
    need = {"cluster": ("set", "window", "res"), "basket": ("set", "line", "res", "per"), "sector": ("set",)}[g["g"]]
    missing = [k for k in need if g.get(k) in (None, "")]
    if missing:
        raise ValueError("a %s grouping names %s: %r" % (g["g"], ", ".join(missing), g))
    import rules as RL
    if g["set"] not in RL.UNIVERSES:
        raise ValueError("a grouping's set is one of the treemap's universes %s: %r" % (", ".join(RL.UNIVERSES), g["set"]))
    if g["g"] == "cluster" and not (isinstance(g["window"], int) and g["window"] >= 2):
        raise ValueError("a cluster grouping's window is a count of candles (2 or more): %r" % (g["window"],))
    if g["g"] == "basket" and not (isinstance(g["per"], int) and g["per"] >= 1):
        raise ValueError("a basket grouping's per is a count of names a box holds (1 or more): %r" % (g["per"],))
    if g["g"] in ("cluster", "basket"):
        XT.size_of(g["res"])                                                  # a candle size, or refused naming it
    return g


def tag(g):
    return "~g" + sel.packed(check(g))


def of_tag(t):
    if not isinstance(t, str) or not t.startswith("~g"):
        raise ValueError("a group tag is ~g<recipe>: %r" % (t,))
    return check(sel.unpacked(t[2:]))


def _label(groups_of):
    """{name: key} -> {name: small int}, keys labelled in first-seen order."""
    lab, out = {}, {}
    for t, k in groups_of.items():
        if k is None:
            continue
        if k not in lab:
            lab[k] = len(lab)
        out[t] = lab[k]
    return out


def _cluster_at(g, ids, end_ns):
    """{name: node id} at one moment: the tree over the window ending there, each name's OWN node (comove._wt_own)."""
    if TREE is not None:
        return TREE(int(end_ns), ids)
    import comove as cm
    S = cm.Struct(g["set"], dq.FLOOR, g["res"], g["window"], int(end_ns))
    if S.j1 - S.j0 - 1 < cm.CMV_MIN_OVERLAP:                                  # the window behind this candle holds too few returns for a correlation (the cut's first candles): no group is known there
        return {}
    own = cm._wt_own(cm.world_tree(S)["root"])
    out = {}
    for nid, atoms in own.items():
        for t in atoms:
            out[t] = nid
    return out


def _cluster(g, M):
    out = np.full((M.n, M.m), -1, dtype=np.int32)
    ids = list(M.ids)
    row = {t: i for i, t in enumerate(ids)}
    member = np.asarray(M.member, dtype=bool)
    for j in range(M.m):
        import derivations as _dv
        _dv.check()                                                           # the asking job's cancellation ends the walk here
        lab = _label(_cluster_at(g, ids, M.ends[j]))
        for t, k in lab.items():
            i = row.get(t)
            if i is not None and member[i, j]:
                out[i, j] = k
    return out


def _basket(g, M, size, parts):
    import facts as _f
    if not XT.nests(XT.Calendar.xnys(), g["res"], size):                       # every candle of the line's size inside one of the cut's: each slot's end is one of the line's ends
        raise ValueError("a basket by %s at %s read at %s candles would need each %s candle as it stands at every %s - not built" % (g["line"], g["res"], size, g["res"], size))
    T = _f.table(g["line"], g["set"], g["res"], parts, MATRIX)
    out = np.full((M.n, M.m), -1, dtype=np.int32)
    rows = np.array([T["row"].get(t, -1) for t in M.ids], dtype=np.int64)
    member = np.asarray(M.member, dtype=bool)
    for j in range(M.m):
        k = int(np.searchsorted(T["ends"], int(M.ends[j]), side="right")) - 1   # the last candle of the line's size ended by this slot's end
        if k < 0:
            continue
        v = np.where(rows >= 0, T["vals"][np.maximum(rows, 0), k], np.nan)
        v = np.where(rows >= 0, np.where(T["member"][np.maximum(rows, 0), k], v, np.nan), np.nan)
        v = np.where(member[:, j], v, np.nan)
        have = np.nonzero(~np.isnan(v))[0]
        if not len(have):
            continue
        order = have[np.argsort(-v[have], kind="stable")]                  # highest first, ties in the table's order
        out[order, j] = (np.arange(len(order)) // int(g["per"])).astype(np.int32)
    return out


def _sector(g, M):
    by = SECTORS if SECTORS is not None else {t: (m or {}).get("sector") for t, m in dq._load()["by_t"].items()}
    out = np.full((M.n, M.m), -1, dtype=np.int32)
    lab = _label({t: by.get(t) for t in M.ids})
    member = np.asarray(M.member, dtype=bool)
    for i, t in enumerate(M.ids):
        if t in lab:
            out[i, member[i]] = lab[t]
    return out


def table(g, size, parts=_c.SESSION):
    """THE GROUP OF EVERY NAME OF THE SET AT EVERY SLOT OF THE CUT at `size`, the whole history, once per (grouping, size, parts) per world."""
    import world as W
    g = check(g)
    ds = dq._load()
    key = (sel.packed(g), size, parts, ds["mtime"], id(MATRIX))
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    mx = ds["matrix"]
    first = int(mx["starts"][0])
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    reach = (lambda s: now if s is None else max(now, int(s[1])))(XT.span(cal, now, size))
    M = (MATRIX or W.matrix)(ds, g["set"], dq.FLOOR, size, first, reach, parts)
    group = {"cluster": lambda: _cluster(g, M), "basket": lambda: _basket(g, M, size, parts), "sector": lambda: _sector(g, M)}[g["g"]]()
    hit = {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64), "ends": np.asarray(M.ends, dtype=np.int64),
           "group": group, "count": [int(group[:, j].max()) + 1 if (group[:, j] >= 0).any() else 0 for j in range(M.m)]}
    while len(_TABLES) >= _KEEP:
        _TABLES.pop(next(iter(_TABLES)))
    _TABLES[key] = hit
    return hit


def members_at(G, name, j):
    """The names sharing `name`'s group at slot j (name included), or [] when it has none there."""
    i = G["row"].get(name)
    if i is None or G["group"][i, j] < 0:
        return []
    k = G["group"][i, j]
    return [G["ids"][r] for r in np.nonzero(G["group"][:, j] == k)[0]]


def _selftest():
    """Groups by hand on matrices built in memory: a cluster grouping with a hand tree (the names a node's own atoms hold share a label, the
    root's atoms and a non-member have none); a basket by a line (the ordering at the last candle of the line's size ended by the slot,
    cut every 2; a name without a value has none; a finer cut refused with the reason); a sector grouping; the tag round trip."""
    import facts as _f
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    global MATRIX, TREE, SECTORS
    C = np.array([[10, 12, 14, 16, 18, 20], [30, 28, np.nan, 26, 24, 22], [11, 13, 16, 16, 30, 30], [5, 5, 5, 5, 5, 5], [1, 2, 3, 4, 5, 6]], dtype=float)
    member = np.ones((5, 6), dtype=bool); member[1, 4] = False
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(6, dtype=np.int64) * S, np.arange(6, dtype=np.int64) * S + S
    ids = ["A", "B", "C", "D", "E"]
    F = {"c": C, "v": np.full((5, 6), 2e6), "vw": C.copy()}

    class _M:
        n, m, fields = 5, 6, ["c", "v", "vw"]
        starts, ends = st_, en_

        def __init__(self):
            self.ids, self.member = list(ids), member

        def vals(self, field, j0, j1, masked=True):
            return F[field][:, j0:j1]
    M = _M()
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    MATRIX = lambda ds, kind, floor, size, a, b, parts: M
    _f.MATRIX = MATRIX
    try:
        _TABLES.clear(); _f._TABLES.clear()
        # the cluster grouping: a hand tree - before slot 3 {A, B} own node x, {C, D} node y, E among the root's atoms; from slot 3 {A, C, E} one node, B and D the root's
        TREE = lambda end_ns, ids_: ({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if end_ns < int(en_[3]) else {"A": "r.0", "C": "r.0", "E": "r.0"})
        g = {"g": "cluster", "set": "sp500", "window": 3, "res": "1D"}
        G = table(g, "1D")
        grp = G["group"]
        chk("A CLUSTER GROUPING AT EVERY SLOT: the names a node's own atoms hold share a label there, the root's atoms have none, and the groups change with the tree (slot 3 on: A, C and E together, B and D none)",
            grp[0, 0] == grp[1, 0] and grp[2, 0] == grp[3, 0] and grp[0, 0] != grp[2, 0] and grp[4, 0] == -1 and grp[0, 3] == grp[2, 3] == grp[4, 3] and grp[1, 3] == -1 and grp[3, 3] == -1
            and G["count"][0] == 2 and G["count"][3] == 1 and members_at(G, "A", 0) == ["A", "B"] and members_at(G, "E", 0) == [] and members_at(G, "A", 5) == ["A", "C", "E"], grp.tolist())
        chk("THE TAG ROUND TRIP: ~g<recipe> back to the grouping; a bad tag refused", of_tag(tag(g)) == g and tag(g).startswith("~g") and _refused(lambda: of_tag("~uxx")), tag(g))
        # the basket grouping: by the close itself at the slot, cut every 2 - slot 0: B 30, C 11, A 10, D 5, E 1 -> boxes {B, C}, {A, D}, {E}; B out of the set at slot 4
        gb = {"g": "basket", "set": "sp500", "line": "close", "res": "1D", "per": 2}
        Gb = table(gb, "1D")
        b_ = Gb["group"]
        chk("A BASKET GROUPING: the members ordered by the line's value at the slot, highest first, cut every 2 - slot 0 boxes {B, C} {A, D} {E}; at slot 4 B is out of the set and has no box, the boxes shift up (C 30, A 18, D 5, E 5)",
            b_[1, 0] == b_[2, 0] == 0 and b_[0, 0] == b_[3, 0] == 1 and b_[4, 0] == 2 and b_[1, 4] == -1 and b_[2, 4] == b_[0, 4] == 0 and b_[3, 4] == b_[4, 4] == 1, b_.tolist())
        chk("A MEMBER WITHOUT A VALUE HAS NO BOX: B's untraded slot 2", b_[1, 2] == -1 and b_[0, 2] == 0 and b_[2, 2] == 0, b_[:, 2].tolist())
        chk("A BASKET AT A CUT FINER THAN ITS LINE'S SIZE IS REFUSED, SAYING WHY", _refused(lambda: table({**gb, "res": "1W"}, "1D"), "as it stands"))
        SECTORS = {"A": "Tech", "B": "Energy", "C": "Tech", "D": None, "E": "Energy"}
        Gs = table({"g": "sector", "set": "sp500"}, "1D")
        s_ = Gs["group"]
        chk("A SECTOR GROUPING: names of one sector share a label on the days they are members; no sector, no group; B out of the set on slot 4",
            s_[0, 0] == s_[2, 0] and s_[1, 0] == s_[4, 0] and s_[0, 0] != s_[1, 0] and s_[3, 0] == -1 and s_[1, 4] == -1 and s_[1, 5] == s_[4, 5], s_.tolist())
        chk("A GROUPING IS CHECKED: an unknown kind, a missing field, a set not the treemap's, a window below 2",
            _refused(lambda: check({"g": "tribe", "set": "sp500"})) and _refused(lambda: check({"g": "cluster", "set": "sp500", "res": "1D"})) and _refused(lambda: check({"g": "sector", "set": "nasdaq"}))
            and _refused(lambda: check({"g": "cluster", "set": "sp500", "window": 1, "res": "1D"})))
    finally:
        MATRIX = None; TREE = None; SECTORS = None; _f.MATRIX = None
        dq._load = load_was
        _TABLES.clear(); _f._TABLES.clear()
    print("groups: ALL PASS" if not fails else "groups: %d FAILED" % len(fails))
    return not fails


def _refused(fn, text=None):
    try:
        fn()
        return False
    except ValueError as ex:
        return text is None or text in str(ex)


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
