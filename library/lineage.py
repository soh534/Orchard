"""THE LINEAGE: A CLUSTER FOLLOWED THROUGH THE PERIODS OF ITS CADENCE (a cluster's own line on the price chart: a calculated QQQ or XLE).
A clustering with a cadence is a sequence of trees, one born at the close of each cadence slot. A LINEAGE is a
circle followed through them: at each birth the circle sharing the most members with it continues it - the treemap's own identification
rule (comove._wt_lineage_match: the mutual largest share of the union; a split's larger fragment keeps the seat, the smaller is born) - so
a lineage is born at its first period and ends at the first birth where no circle continues it. Its members in a period are the circle's
names in the set at the birth, every name under it that exists there (a name that no longer trades sits in the lifelong tree's matrix
because it traded once, but in no cluster a person can hold: a circle with fewer than two living names is no lineage). Its bearer (the name that stands for it) is what the treemap calls its circle at that moment
(comove.cluster_names_resolved: the largest market cap under it, the name kept by continuity while its bearer stays) - one naming for
the treemap and the stack.

  ITS LINE (LineagePath, read by group_line.columns like any group's path): the members of each period at equal weight, rebalanced at
  every candle of the clustering's size - the step from one candle's end to the next is the mean of close / previous close over the
  members of the period IN FORCE WHEN THE CANDLE BEGAN (the last birth at or before its start), priced at both (fewer than two: no step) -
  so the members chosen at a re-forming close take effect from the next candle, never the one that ended at that close (A LINEAGE'S
  MEMBERS TAKE EFFECT FROM THE CANDLE AFTER THE RE-FORMING, so the lines are causal: the engine's own law,
  the orders for candle i from the state at candle i-1's close - a member nobody could have held through a candle earns nothing in it);
  the whole path scaled to 100 at the candle holding its first birth; before the first birth the line
  carries its past with its first members, as a circle's line does (prices before the lineage existed are not forward-looking, only
  trading there would be); after the birth that ended it, nothing. Inside a candle under way: the level at the last ended candle times
  the mean of last price / that close over the members in force when the candle began. Each member's own line in the line's units: 100
  x its close / its close at the first birth (a member priced there).

  THE TABLE (table): per period its birth, its tree's key and every lineage's node, members and bearer - kept on disk under
  DERIVED/lineage (its path names the table's version: v2) and resumed from the first period whose tree changed (a period whose structure key is the kept one is read, never
  rebuilt; the keys are the structures' own, computed without building a tree). MADE ONCE ON THE MACHINE (kept.one: one process makes a key, every other waits
  for it and reads the file); its making goes on while any ask wants it and stops at the next birth when none does; every ask waiting on it
  says how far it is (done of total births) on its own job, and /lineages' answer says the same (progress).

  table(g) -> {"births": [ns], "keys": [key], "periods": [{id: {"node", "members", "top"}}], "born": {id: ns}, "ended": {id: ns or None}, "names": {id: bearer}}
  alive(g, b) -> the lineages in force at the moment b: [{"id", "name", "n", "since", "node", "members"}], largest first
  table_async(g) -> the table when built, else None (a build started or on its way); progress(g) -> (done, total) or None
  members_at(recipe) / first_birth(recipe): the recipe {"kind": "lineage", "set", "window", "res", "cadence", "id", "as_of"}

Run: python lineage.py (the rig: hand trees over three periods, a hand matrix - the ids, the births, the ends, the bearers, the chained line)."""
import hashlib
import json
import os
import sys
import threading
from memo import Memo

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import asking
import candles as _c
import dataset_query as dq
import exchange_time as XT
import group_line as _gl
import selection as sel
import timeline as TL
import fileio
import world as _world
from paths import kept_dir

TABLE_DIR = kept_dir("lineage")
TREES = None                                      # rigs only: birth_ns -> a tree dict ({"root": ..., "key": ..., "inside": the names in the set at the birth}) or None (no tree in force yet)
BIRTHS = None                                     # rigs only: the births (ns) in place of the calendar's cadence slots
MATRIX = None                                     # rigs only: (ids, size, b, parts) -> a world.Matrix of the named ids in place of the world's read (_members_matrix) - kept by the one rule, world.set_id of what it holds
VERSION = None                                    # rigs only: () -> what the table read, in place of the world's cells through its last birth
_TABLES = Memo(8)                                 # the lineage tables kept in memory per process (memo.py: the request threads share it)


def check(g):
    import groups as _g
    g = _g.check(g)
    if g["g"] != "cluster" or not g.get("cadence"):
        raise ValueError("a lineage follows a cluster grouping with a cadence: %r" % (g,))
    return g


def _key(g, read):
    return (sel.packed(g), read)


def births(g, reach=None):
    """THE PERIODS: the ends of the cadence slots ended by `reach` (now), from the data's first candle - each the birth of a clustering."""
    if BIRTHS is not None:
        return [int(b) for b in BIRTHS if reach is None or int(b) <= int(reach)]
    cal = XT.Calendar.xnys()
    parts = _c.SESSION
    first_ns = int(dq._load()["matrix"]["starts"][0])
    now = XT.now_ns() if reach is None else int(reach)
    return [int(e) for s, e in XT.slots(cal, first_ns, now, g["cadence"], parts) if int(e) <= now]


def _struct(g, birth):
    import comove as cm
    return cm.struct_of(_spec(g, birth))                  # ONE DEFINITION OF A BIRTH'S STRUCTURE: the line its helper is handed


def _tree(g, birth):
    """The tree born at `birth`, its key, its structure and the names in the set there (comove.in_the_set), or (None, key, None, None)
    where no tree is in force yet (too few returns behind the moment)."""
    import comove as cm
    if TREES is not None:
        t = TREES(int(birth))
        return (t, t["key"], None, set(t["inside"])) if t else (None, "none", None, None)
    S = _struct(g, birth)
    key = S.key + "|" + cm.wtree()
    try:
        return cm.world_tree(S), key, S, cm.in_the_set(S)
    except ValueError:
        return None, "none", None, None


def _bearers(S, tree, prev_birth, by, mem):
    """{node id: the name that stands for the circle} - THE TREEMAP'S OWN NAME (comove.cluster_names_resolved: one name a circle, none on two, the older lineage
    keeps a bearer), so a lineage is called what the treemap calls its circle at that moment; a rig's hand tree goes through the same rule over its members."""
    import comove as cm
    if S is None:
        return cm.distinct_names({nid: ((0, -len(mem[nid])), None, _ranked(by[nid], list(mem[nid]))) for nid in mem})
    nm = cm.cluster_names_resolved(S, prev_birth)
    return {nid: nm[nid]["name"] for nid in mem}


def _struct_key(g, birth):
    """The structure's key at the birth without building its tree (the closes it hashes) - what tells a kept period from a changed one."""
    import comove as cm
    if TREES is not None:
        t = TREES(int(birth))
        return t["key"] if t else "none"
    try:
        return _struct(g, birth).key + "|" + cm.wtree()
    except ValueError:
        return "none"


def _nodes(tree, inside):
    """{node id: node} for every non-root node, and {node id: the names it holds at its moment} (comove.circle_names, the root left out) for
    every circle holding two or more: fewer than two names in the set is no lineage (no line, nothing to hold)."""
    import comove as cm
    by = {}

    def walk(nd, depth):
        if depth > 0:
            by[nd["id"]] = nd
        for c in nd.get("children") or []:
            walk(c, depth + 1)
    walk(tree["root"], 0)
    mem = {nid: whole for nid, (_own, whole) in cm.circle_names(tree, inside).items() if nid != tree["root"]["id"] and len(whole) >= 2}
    return by, mem


def _ranked(nd, members):
    """A rig's hand circle's members, best first: its top dollar-volume member when the tree names one among its members, then in order."""
    t = nd.get("topdv")
    return ([t] if isinstance(t, str) and t in members else []) + [m for m in members if m != t]


def _read_of(g):
    """WHAT A KEPT TABLE READ (2026-11-04): the set's names' candles through the last birth and who was in the set then (world.set_id), through JSON - the form the table is written in. A rebuild that
    moved neither is the same table, nothing keyed: a process paid 5 s for 106 periods (20 s for 461), a table, at every move of the world's version, and that moved about every 15 minutes
    with no candle changed."""
    if VERSION is not None or TREES is not None:
        v = VERSION() if VERSION is not None else "rig"
    else:
        ds = dq._load_full()
        bs = births(g)
        first = int(ds["matrix"]["starts"][0])
        v = _world.set_id(_world.matrix(ds, g["set"], dq.FLOOR, g["res"], first, bs[-1] if bs else first, _c.SESSION))
    return json.loads(json.dumps(v))


def _table_code():
    """The code a lineage table is made by, derived: never a version written by hand."""
    if "code" not in _CODE:
        import kept as KP
        _CODE["code"] = KP.code_id(_build, follow=True)
    return _CODE["code"]


_CODE = {}


def _path_of(g):
    return TABLE_DIR / ("table_" + hashlib.sha1((sel.packed(g) + "|" + _table_code()).encode()).hexdigest()[:16] + ".json")   # v3 (2026-10-30 night): the members are the names in the set at the birth; v4 (2026-11-03): one name a circle (comove.distinct_names)


def _load(path):
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _save(path, T):
    if TABLE_DIR is None:
        return
    try:
        TABLE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = fileio.tmp_of(path)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(T, f)
        tmp.replace(path)
    except Exception:
        pass


class Ahead:
    """THE WALKER OWNS ITS HELPERS (2026-11-16): the trees of the births ahead of a walk are made side by side by processes the walker starts
    itself, each its child, standing below normal under a walker of the user's or of the landing's and as a session's own under a session's walker (env.at_most),
    each making and keeping a tree by its structure and nothing else (comove.make_trees). THE COUNT FOLLOWS THE WALK, NOT THE MACHINE: one
    helper starts with the walk; one more starts only when the walker has reached a birth whose tree has not landed (it waited), every helper
    started so far has delivered a tree (a start-up is not hunger) and they are fewer than the machine's cores - none while made trees wait
    for the walker. The births are handed out in birth order and the walker takes each tree in that order as it lands, reading it where every
    tree is read (world_tree, the kept file); it alone matches, names and writes the table. The server's compute pool is not shared, queued
    for or measured; two walks at once each own their helpers. A helper's stderr is the walker's; a helper that ends unasked is said with its
    exit code and hands the birth it held to the walker, whose read makes it - the walk goes on. stop() ends every helper whole
    (procs.kill_tree); a walker that dies closes their pipes, and each ends after the line it holds."""
    CMD = None                                     # rigs only: the helper's command line in place of comove's --make-trees

    def __init__(self, specs):
        self._lock = threading.Lock()
        self._todo = list(specs)                   # [(birth, its structure's line)], in birth order
        self.done = {b: threading.Event() for b, _q in self._todo}
        self.procs = []
        self.delivered = {}                        # pid -> the trees that helper has delivered
        self._feeding = 0
        self._stopping = False
        self._at = (self._todo[0][0] - 1) if self._todo else 0       # the births the walker has passed: through this one (reach)
        if self._todo:
            self._start()

    def _start(self):
        import subprocess
        cmd = self.CMD or [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "comove.py"), "--make-trees"]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=dict(os.environ, ORCHARD_PRIORITY=env.at_most(env.BACKGROUND)))   # its stderr the walker's; never above the walker nor above the landing's
        with self._lock:
            self.procs.append(p)
            self.delivered[p.pid] = 0
            self._feeding += 1
        threading.Thread(target=self._feed, args=(p,), name="a walker's helper", daemon=True).start()

    def _feed(self, p):
        try:
            while True:
                with self._lock:
                    while self._todo and self._todo[0][0] <= self._at:
                        self.done[self._todo.pop(0)[0]].set()       # a birth the walker has passed: none of a helper's work
                    if not self._todo:
                        return
                    b, q = self._todo.pop(0)
                try:
                    p.stdin.write(json.dumps(q) + "\n")
                    p.stdin.flush()
                    line = p.stdout.readline()
                    while line and not line.startswith("TREE "):
                        line = p.stdout.readline()
                    if not line:
                        self._ended(p)
                        return                     # the helper ended: the birth it held is the walker's own
                    with self._lock:
                        self.delivered[p.pid] += 1
                except (OSError, ValueError):
                    self._ended(p)
                    return                         # its pipe closed under it: the same
                finally:
                    self.done[b].set()
        finally:
            try:
                p.stdin.close()
            except (OSError, ValueError):
                pass
            with self._lock:
                self._feeding -= 1
                last = self._feeding == 0
            if last:                               # no helper left: every birth not made is the walker's own
                for ev in self.done.values():
                    ev.set()

    def reach(self, b):
        """The walker is at birth b: the births before it are none of a helper's work any more."""
        with self._lock:
            self._at = max(self._at, int(b) - 1)

    def _ended(self, p):
        """A helper whose pipe went quiet: said with its exit code unless the walker stopped it."""
        if self._stopping:
            return
        code = p.wait()
        print("lineage: a tree helper (pid %d) ended unasked, exit code %s; the walk goes on" % (p.pid, code), file=sys.stderr, flush=True)

    def wait(self, b, check):
        """Until the tree of birth b has landed, or no helper holds it; `check` at each look (the making's step: it stops when nobody wants
        the table). Reaching it unlanded is the walk's hunger: one more helper, when every helper started has delivered and they are fewer
        than the cores."""
        ev = self.done.get(int(b))
        if ev is None or ev.is_set():
            return
        with self._lock:
            grow = self._todo and self._feeding > 0 and all(n > 0 for n in self.delivered.values()) and len(self.procs) < (os.cpu_count() or 1)
        if grow:
            self._start()
        while not ev.wait(0.2):
            check()

    def stop(self):
        import procs
        self._stopping = True
        for p in self.procs:
            procs.kill_tree(procs.of(p.pid))


def _spec(g, birth):
    """The structure of the tree born at `birth`, as a helper's line (comove.make_trees): what _struct builds; and whether its walker may ask for
    what is not held (asking): a helper is another process, and the fact goes with the work."""
    return {"set": g["set"], "floor": dq.FLOOR, "res": g["res"], "win": g["window"], "b": int(birth), "asks": asking.allowed()}


def _held(g, key, read, seen):
    """THE TABLE OF THIS WORLD WHEN IT IS KEPT: in memory, else its file read whole when it read what this world holds through the same
    births - the per-period keys are for a world that moved (a version, a new period). The file read is left in `seen` for the making."""
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    bs = births(g)
    kept = _load(_path_of(g)) if TABLE_DIR is not None else None
    seen.update(births=bs, kept=kept)
    if kept is not None and kept.get("read") == read and [int(x) for x in kept.get("births", [])] == [int(x) for x in bs]:
        return _TABLES.put(key, kept)
    return None


def _said(g):
    return "the history of the lifelong clusters re-formed every %s" % XT.words(g["cadence"])


def _one(g, begin=False):
    """The table through the one making of its key on the machine (kept.one; begin: started with the machine's own want, None until made)."""
    import kept as KP
    read, seen = _read_of(g), {}
    key = _key(g, read)
    args = (("lineage table", key), _path_of(g) if TABLE_DIR is not None else None, lambda: _held(g, key, read, seen),
            lambda step: _TABLES.put(key, _build(g, read, seen["births"], seen["kept"], step)), _said(g))
    return KP.begin(*args) if begin else KP.one(*args)


def _build(g, read, bs, kept, step):
    """The table made, from the periods the kept one still holds on; step(done, total) at each birth compared and walked."""
    skeys, k0 = [], 0
    while kept is not None and k0 < min(len(bs), len(kept["births"])) and int(kept["births"][k0]) == int(bs[k0]):
        step(k0, len(bs))
        skeys.append(_struct_key(g, bs[k0]))
        if kept["keys"][k0] != skeys[k0]:
            break
        k0 += 1                                                       # the periods the kept table holds: no tree asked for them
    ahead = None
    if TREES is None:                                                 # the trees ahead of the walk, made side by side by its own helpers (a kept one a helper reads and passes; one the walker has passed it skips)
        ahead = Ahead([(int(b), _spec(g, b)) for b in bs[k0:]])
    try:
        return _walk(g, bs, skeys, kept, read, ahead, step)
    finally:
        if ahead is not None:
            ahead.stop()


def _walk(g, bs, skeys, kept, read, ahead, step):
    """The walk through the births in order: each period's lineages matched to the period before, named and written - by the walker alone."""
    import comove as cm
    path = _path_of(g) if TABLE_DIR is not None else None
    T = {"births": [], "keys": [], "periods": [], "born": {}, "ended": {}, "names": {}, "read": read}
    prev_mem, prev_ids, prev_birth = None, {}, None
    n = len(bs)
    for k, birth in enumerate(bs):
        step(k, n)
        skey = skeys[k] if k < len(skeys) else _struct_key(g, birth)   # the birth's structure, made once here and read again by its tree, its names and the next birth's match (comove's memo)
        if ahead is not None:
            ahead.reach(birth)
        if kept is not None and k < len(kept["births"]) and int(kept["births"][k]) == int(birth) and kept["keys"][k] == skey:
            per = kept["periods"][k]                                 # the period's tree unchanged: the kept lineages, by the key alone
        else:
            kept = None                                              # from the first changed period on, every period is computed (the ids depend on the chain)
            if ahead is not None and skey != "none" and cm.cached_tree(skey.rsplit("|", 1)[0]) is None:
                ahead.wait(birth, lambda: step(k, n))                                    # its tree made ahead by a helper; read below where every tree is read
            tree, tkey, S, inside = _tree(g, birth)
            if tree is None:
                per = {}
            else:
                by, mem = _nodes(tree, inside)                            # A CLUSTERING IN FORCE IS MADE OF THE NAMES IN THE SET AT ITS MOMENT: the names each circle holds there (comove.circle_names), the one reading the cluster recipe and the map's boxes make
                bearer = _bearers(S, tree, prev_birth, by, mem)
                match = cm._wt_lineage_match(mem, prev_mem) if prev_mem else {}
                per = {}
                for nid, names in mem.items():
                    lid = prev_ids.get(match.get(nid)) if nid in match else None
                    if lid is None:
                        lid = XT.wall(int(birth))[:10] + "|" + nid       # born here: named by its birth and its circle's place in that tree
                    per[lid] = {"node": nid, "members": list(names), "top": bearer.get(nid)}
            skey = skey if skey != "none" or per else "none"
        T["births"].append(int(birth)); T["keys"].append(skey); T["periods"].append(per)
        for lid, rec in per.items():
            if lid not in T["born"]:
                T["born"][lid] = int(birth)
            if rec["top"]:
                T["names"][lid] = rec["top"]                             # what the treemap calls the circle in this period (its registry keeps a name while the bearer stays)
        prev_mem = {rec["node"]: rec["members"] for rec in per.values()} if per else prev_mem
        prev_ids = {rec["node"]: lid for lid, rec in per.items()} if per else prev_ids
        prev_birth = int(birth) if per else prev_birth
    seen = set()
    for k in range(len(T["periods"]) - 1, -1, -1):                   # the end: the first birth after a lineage's last period
        for lid in T["periods"][k]:
            if lid not in seen:
                seen.add(lid)
                T["ended"][lid] = int(T["births"][k + 1]) if k + 1 < len(T["births"]) else None
    if path is not None:
        _save(path, T)
    return T


def table(g):
    """THE LINEAGE TABLE of a clustering with a cadence, the whole history: made once on the machine per (grouping, world, code), kept."""
    return _one(check(g))


def table_async(g):
    """The table when it is made, else None - its making started (or on its way) with the machine's own want; progress(g) says how far."""
    return _one(check(g), begin=True)


def progress(g):
    """(done, total) of the table's making - this process's, or the maker's on the machine it waits for - or None."""
    import kept as KP
    g = check(g)
    return KP.progress(("lineage table", _key(g, _read_of(g))))


def born_at(g, b):
    """The birth in force at the moment b: the end of the last cadence slot ended by b (BIRTHS in a rig: the last birth at or before b). A
    moment after this instance's now is its now (exchange_time.by_now): a cadence close after now is not a birth yet."""
    b = XT.by_now(b)
    if BIRTHS is not None:
        bs = [int(x) for x in BIRTHS if int(x) <= int(b)]
        return bs[-1] if bs else None
    slot = XT.ended_by(XT.Calendar.xnys(), int(b), g["cadence"], _c.SESSION)
    return int(slot[1]) if slot is not None else None


def _period_at(T, b):
    bb = born_at_table(T, b)
    return bb


def born_at_table(T, b):
    """The index of the period in force at b: the last birth at or before b (group_line.period_at, the one rule), or None."""
    k = int(_gl.period_at(T["births"], int(b)))
    return k if k >= 0 else None


def alive(g, b):
    """The lineages in force at the moment b (the period born at the last cadence close ended by b), largest first:
    {id, name, n, since (ms), node, members}; [] before any period."""
    g = check(g)
    T = table(g)
    k = born_at_table(T, b)
    if k is None:
        return []
    per = T["periods"][k]
    out = [{"id": lid, "name": T["names"].get(lid), "n": len(rec["members"]), "since": int(T["born"][lid]) // 1_000_000, "node": rec["node"], "members": rec["members"]} for lid, rec in per.items()]
    out.sort(key=lambda x: (-x["n"], x["id"]))
    return out


def _grouping(r):
    return {"g": "cluster", "set": r["set"], "window": r["window"], "res": r["res"], "cadence": r["cadence"]}


def label(g, lid):
    return label_in(table(g), lid)


def label_in(T, lid):
    """A LIFELONG CLUSTER IN WORDS (2026-11-03, a book's trade list names what it traded): what the treemap calls its circle (its bearer's
    ticker), how many names it held in its last period, since its birth."""
    n = next((len(per[lid]["members"]) for per in reversed(T["periods"]) if lid in per), 0)
    born = T["born"].get(lid)
    return "%s cluster \u00b7 %d names \u00b7 since %s" % (str(T["names"][lid]).split("@")[0], n, XT.wall(int(born))[:10] if born is not None else "?")


def members_at(recipe):
    """The lineage's members in the period in force at the recipe's moment (sel.chosen) - the names the instrument holds then."""
    r = sel.check(recipe)
    T = table(_grouping(r))
    k = born_at_table(T, sel.chosen(r))
    rec = T["periods"][k].get(r["id"]) if k is not None else None
    if rec is None:
        raise ValueError("no lineage %s is in force at %s" % (r["id"], XT.wall(sel.chosen(r))))
    return list(rec["members"])


def first_birth(recipe):
    r = sel.check(recipe)
    T = table(_grouping(r))
    if r["id"] not in T["born"]:
        raise ValueError("no lineage %s in %s" % (r["id"], sel.packed(_grouping(r))))
    return int(T["born"][r["id"]])


def in_force_to(g, lids, b):
    """THE LAST MOMENT EACH LINEAGE LIVED, SEEN FROM THE MOMENT b (ms): {id: ms}. A lineage lives from its first birth to the birth that ended
    it (in force at every moment m with born <= m < ended, members_at's own reading); a record of it names a moment of its life. Seen from b:
    a lineage still living at b is as of b; one that ended before b is as of the millisecond holding the nanosecond before the birth that
    ended it - the last moment members_at answers it. Refused where an id is not in the table and where b is before its first birth."""
    g = check(g)
    T = table(g)
    out = {}
    for lid in lids:
        if lid not in T["born"]:
            raise ValueError("no lineage %s in %s" % (lid, sel.packed(g)))
        if int(T["born"][lid]) > int(b) * 1_000_000:
            raise ValueError("lineage %s was not yet born at %s" % (lid, XT.wall(int(b) * 1_000_000)))
        ended = T["ended"].get(lid)
        out[lid] = int(b) if ended is None or int(ended) > int(b) * 1_000_000 else (int(ended) - 1) // 1_000_000
    return out


def innermost(per):
    """A NAME INSIDE NESTED CLUSTERS IS SAID BY THE INNERMOST ONE THAT HELD IT: over a period's lineages ({id: {members}}), each name ->
    the lineage holding it with the fewest names - the smallest set that held it (equal sizes: the smaller id) - one answer whatever the
    order the table lists them in."""
    best = {}
    for lid, rec in per.items():
        k = (len(rec["members"]), lid)
        for t in rec["members"]:
            if t not in best or k < best[t]:
                best[t] = k
    return {t: k[1] for t, k in best.items()}


NO_CLUSTER = "in no lifelong cluster of this clustering then"   # a name out of force that no lifelong cluster of the same clustering held in that period


def _in_force(pbirths, pmems, ended_at, names, starts, ends):
    """THE MEMBERS IN FORCE (the one rule): names x candles - the period whose birth is the last at or before the candle's start (before the first birth, the first members' picture); none for a candle ending after the birth that ended the lineage."""
    st = np.asarray(starts, dtype=np.int64)
    row = {t: i for i, t in enumerate(names)}
    k = np.maximum(_gl.period_at(pbirths, st), 0)
    mask = np.zeros((len(names), len(st)), dtype=bool)
    for p_, mem in enumerate(pmems):
        cols = np.flatnonzero(k == p_)
        rows = [row[t] for t in mem if t in row]
        if rows and len(cols):
            mask[np.ix_(rows, cols)] = True
    if ended_at is not None:
        mask[:, np.asarray(ends, dtype=np.int64) > int(ended_at)] = False   # after the birth that ended it: nothing (the candle ending at that birth is the last)
    return mask


def _members_matrix(ids, size, b, parts):
    """THE MEMBERS' CANDLES, ONE READ: the world matrix over the named ids at a size from the data's first candle to b - a rig's hand matrix
    (MATRIX) in its place, read and keyed by the same rule as the world's (world.set_id of what it holds)."""
    if MATRIX is not None:
        return MATRIX(list(ids), size, int(b), parts)
    ds = dq._load()
    return _world.matrix(ds, "full", dq.FLOOR, size, int(ds["matrix"]["starts"][0]), int(b), parts, ids=list(ids))


def members_read(r, b, parts):
    """WHAT A LINEAGE'S MEMBERS READ, READ ONCE (group_line.members_read): its clustering's table by what the table read (_key: who held a name
    in each period, the births, the endings) and its members' candles - every period's - at its size to the moment reached (world.set_id of
    the matrix read), handed to the making. One key rule: a rig's hand matrix is read and keyed as the world's."""
    g = _grouping(r)
    T = table(g)
    lid = r["id"]
    ids = sorted(set().union(*[set(per[lid]["members"]) for per in T["periods"] if lid in per]))
    Mx = _members_matrix(ids, r["res"], b, parts)
    return {"id": ("lineage", _key(g, _read_of(g)), sel.encode(r), tuple(parts), int(b), _world.set_id(Mx)), "make": lambda: LineageMembers(r, b, parts, cells=lambda _ids: _gl._cells_of(Mx))}


class LineageMembers(_gl.Members):
    """A LINEAGE'S MEMBERS (the group_line.Members of a lifelong cluster) over the whole history to the moment b: the members of each period
    it lived through (pbirths, pmems), each in force from the candle that begins at or after its birth (`kidx`: the period in force over
    each candle), none after the re-forming that ended it (`ended_at`); its moment is its first birth. `cells`: the members' candles sliced
    from one read of every lineage's (lineage.lines)."""

    def __init__(self, recipe, b, parts, cells=None):
        r = sel.check(recipe)
        T = table(_grouping(r))
        lid = r["id"]
        ks = [k for k, per in enumerate(T["periods"]) if lid in per]
        if not ks:
            raise ValueError("no lineage %s" % lid)
        self.ended_at = T["ended"].get(lid)
        self._T = T                                                  # the clustering's table: who held a name in each period (held_by)
        self.pbirths = np.asarray([int(T["births"][k]) for k in ks], dtype=np.int64)
        self.pmems = [list(T["periods"][k][lid]["members"]) for k in ks]
        ids = sorted(set().union(*[set(m_) for m_ in self.pmems]))
        if cells is not None:
            cells = cells(ids)                                       # sliced from one read of every lineage's members (lineage.lines), or the read its key was made from (members_read)
        else:
            cells = _gl._cells_of(_members_matrix(ids, r["res"], b, parts))
        self._lay(ids, int(self.pbirths[0]), cells)
        self.row = {t: i for i, t in enumerate(self.names)}
        self.kidx = np.maximum(_gl.period_at(self.pbirths, self.starts), 0)   # the period in force when each candle began - the last birth at or before its start (A LINEAGE'S MEMBERS TAKE EFFECT FROM THE CANDLE AFTER THE RE-FORMING, 2026-10-31); before the first birth its past, with the first members

    def periods(self):
        """THE MEMBERS OVER TIME: [(the birth they take effect from, their names)] - one per re-forming the lineage lived through."""
        return [(int(b), list(m)) for b, m in zip(self.pbirths.tolist(), self.pmems)]

    def members_at(self, starts, ends):
        """THE MEMBERS IN FORCE AT EACH CANDLE of `starts` / `ends` (epoch ns): (names, names x candles) - the period whose birth is the last
        at or before the candle's start (before the first birth, the first members' picture, as the line has it); none for a candle ending
        after the birth that ended the lineage. The members' own mask is this at their candles."""
        return list(self.names), _in_force(self.pbirths, self.pmems, self.ended_at, self.names, starts, ends)

    def held_by(self, cands):
        """WHO HELD EACH NAME WHERE IT IS NOT IN FORCE, at the candles of the recipe's size `cands` (indexes): the lifelong cluster of the same
        clustering holding it in the period in force when the candle began - the innermost of those that did (innermost) - in its own
        words (label_in), or words that none did -> (words,
        names x candles: the index of its words, -1 where it is in force)."""
        T, cands = self._T, np.asarray(cands, dtype=np.int64)
        tk = np.maximum(_gl.period_at(T["births"], np.asarray(self.starts, dtype=np.int64)[cands]), 0)
        words, at = [], {}
        out = np.full((len(self.names), len(cands)), -1, dtype=np.int64)
        force = self.mask[:, cands]
        for k in np.unique(tk).tolist():
            cols = np.flatnonzero(tk == k)
            holder = innermost(T["periods"][k])
            for i, t in enumerate(self.names):
                off = cols[~force[i, cols]]                          # its candles of this period out of force: the only ones that need words
                if not len(off):
                    continue
                lid = holder.get(t)
                w = label_in(T, lid) if lid is not None else NO_CLUSTER
                if w not in at:
                    at[w] = len(words)
                    words.append(w)
                out[i, off] = at[w]
        return words, out


class LineagePath(_gl.Path):
    """THE LINEAGE'S LINE AT ITS CLUSTERING'S SIZE over the whole history to the moment b - a group_line.Path (A LINEAGE'S PATH IS A PATH,
    2026-11-01: a copy of the shape lacked the byte weight the lines' memo reads, and every lineage line answered 500) built on its
    members (LineageMembers): its own construction and its own inside rule, the rest of the shape the Path's - the members of each period at
    equal weight, rebalanced at every candle, chained across the periods, 100 at the candle holding the first birth."""

    def __init__(self, M, avg):
        self._on(M)
        self.ended_at, self.row, self.mask, self.pbirths, self.pmems, self.kidx = M.ended_at, M.row, M.mask, M.pbirths, M.pmems, M.kidx
        self.avg = _gl.check_avg(avg)                                # THE AVERAGING (2026-11-02): rebalanced each candle, when its members change, or bought and held
        self.hold = self.avg == "hold"
        C = np.asarray(self.C, dtype=np.float64)
        n, m = C.shape
        mask, kidx = self.mask, self.kidx
        import world as _w
        prev, cur = np.asarray(self.last, dtype=np.float64)[:, :-1], C[:, 1:]
        ok = _w.counted(mask[:, 1:], cur) & (prev > 0) & (cur > 0)    # a member counts at a candle it has (world.counted), its change since its last close - a return's whole change, once
        mean = _gl._mean_ratio(cur, prev, ok)
        valid = ~np.isnan(mean)
        eq = np.full(m, np.nan)
        if valid.any():
            gg = np.cumprod(np.where(valid, np.nan_to_num(mean, nan=1.0), 1.0))
            eq[1:] = np.where(valid, 100.0 * gg, np.nan)
            eq[int(np.argmax(valid))] = 100.0
        b0 = self.b0                                                 # THE BIRTH CANDLE HOLDS THE MOMENT: the last candle begun before the first birth (its members')
        self.basej = np.full(m, -1, dtype=np.int64)                  # a held stretch's base close: the candle whose close the weights were set at (-1: none)
        if self.avg == "members" and valid.any():
            eq = self._held_levels(eq, int(np.argmax(valid)), np.concatenate([[False], kidx[1:] != kidx[:-1]]))
        elif self.avg == "hold" and self.b0 is not None and eq[self.b0] == eq[self.b0]:
            eq = self._held_levels(eq, self.b0, np.zeros(m, dtype=bool))
        self.eq = eq
        self.base = np.full(n, np.nan)
        self.scale = float("nan")
        L = np.full(m, np.nan)
        if self.b0 is not None and eq[b0] == eq[b0] and eq[b0] > 0:
            self.scale = 100.0 / eq[b0]
            L = eq * self.scale
        if self.ended_at is not None:
            L = np.where(self.ends > int(self.ended_at), np.nan, L)
        self.L = L
        self.Lo = self._opens()                                      # THE INSTRUMENT'S OPEN (2026-11-02): what following the line from the close before is worth at the members' opens
        self.mbase, self.mref = _gl.member_base(C, L, b0)           # each name's base in the line's units: the one rule (group_line.member_base)

    def _held_levels(self, eq, b, reform):
        """THE HELD LINE FROM THE CANDLE b ON (2026-11-02): equal weights over the members in force priced at b's close, each member's
        weight riding its own price (one that stops trading keeps its last close); at a candle j where `reform[j]` - a new period begins
        (rebalanced when its members change) - the weights are set equal again at the close before it over the new period's members priced
        there. Before b, the rebalanced levels `eq` as they are; fewer than two members priced at a base: the level stands until the next."""
        Cf, mask = self.last, self.mask
        out = eq.copy()
        m = len(eq)
        cuts = (np.flatnonzero(reform[b + 1:]) + b + 1).tolist()           # the candles a new period begins at: each a stretch of its own (A LINE IS STEPPED OVER ITS STRETCHES, NEVER CANDLE BY CANDLE, 2026-11-06: 186,694 calls a moved candle over 84 lines)
        for lo, hi in zip([b + 1] + cuts, cuts + [m]):
            if lo >= hi:
                continue
            base = lo - 1 if lo in cuts else b                        # the close the weights were set at: before the period's first candle
            rows = (mask[:, lo] if lo in cuts else mask[:, min(b + 1, mask.shape[1] - 1)]) & (Cf[:, base] > 0)
            self.basej[lo:hi] = base
            if rows.sum() >= 2:
                with np.errstate(invalid="ignore", divide="ignore"):
                    out[lo:hi] = out[base] * np.mean(Cf[:, lo:hi][rows] / Cf[rows, base][:, None], axis=0)   # the stretch's candles, then its members: never a copy of every member's whole history per stretch
            else:
                out[lo:hi] = out[base]                                # fewer than two priced at the base: the level stands
            b = base
        return out

    def _opens(self):
        """A LIFELONG CLUSTER'S OPEN (2026-11-02, an instrument with an open and a close: what a book buying it at the open buys into): at
        each candle j, the line's holdings set at the close before - rebalanced each candle: the level at j - 1 times the mean of each member
        in force's open / its close at j - 1 (the members priced at both); in a held stretch: the level at its base close times the mean of
        each held member's open / its close at the base (a member with no open keeps its last close) - scaled as the line is; NaN where the
        line has no level before it, or the lineage has ended."""
        O, C, Cf, mask = np.asarray(self.O, dtype=np.float64), np.asarray(self.C, dtype=np.float64), self.last, self.mask
        n, m = C.shape
        eqo = np.full(m, np.nan)
        if m < 2 or self.scale != self.scale:
            return eqo
        import world as _w
        prev = np.concatenate([np.full((n, 1), np.nan), Cf[:, :-1]], axis=1)   # each member's last close before the candle: one back from a gap opens against it
        ok = _w.counted(mask, O) & (prev > 0) & (O > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            reb = np.where(ok, O / np.where(ok, prev, 1.0), 0.0)
        cnt = ok.sum(axis=0)
        eq_prev = np.concatenate([[np.nan], self.eq[:-1]])
        eqo = np.where(cnt >= 2, eq_prev * reb.sum(axis=0) / np.maximum(cnt, 1), np.nan)   # rebalanced at the close before
        if self.avg != "rebal":
            Cprev = np.concatenate([np.full((n, 1), np.nan), Cf[:, :-1]], axis=1)
            Oeff = np.where(O > 0, O, Cprev)                          # a member with no open keeps its last close
            bj = self.basej
            edge = np.flatnonzero(np.concatenate([[True], bj[1:] != bj[:-1]]))   # each held stretch: the candles sharing one base close, from one edge to the next
            ends_ = np.concatenate([edge[1:], [m]])
            for lo, hi in zip(edge.tolist(), ends_.tolist()):
                if bj[lo] < 0:
                    continue
                base = int(bj[lo])
                rows = (mask[:, lo] if self.avg == "members" else mask[:, min(self.b0 + 1, m - 1)]) & (Cf[:, base] > 0)
                if rows.sum() >= 2:
                    with np.errstate(invalid="ignore", divide="ignore"):
                        eqo[lo:hi] = self.eq[base] * np.mean(Oeff[:, lo:hi][rows] / Cf[rows, base][:, None], axis=0)
                else:
                    eqo[lo:hi] = self.eq[base]
        Lo = eqo * self.scale
        if self.ended_at is not None:
            Lo = np.where(self.ends > int(self.ended_at), np.nan, Lo)
        return Lo

    def held(self, q):
        """Is candle q inside a held stretch (rebalanced when its members change: every candle after the line's first base; bought and
        held: after the birth)."""
        return self.avg != "rebal" and 0 <= q < len(self.basej) and self.basej[q] >= 0

    def inside(self, q, px):
        """The value inside candle q: the level at q - 1 times the mean of last price / the close at q - 1 over the members in force when
        candle q began (the last birth at or before its start), traded inside it; in a held stretch the level at its base close times the
        mean of each held member's last price / its close there."""
        if q < 1 or q >= self.mask.shape[1] or self.eq[q - 1] != self.eq[q - 1] or self.scale != self.scale:
            return np.full(px.shape[1], np.nan)
        if self.ended_at is not None and int(self.ends[q]) > int(self.ended_at):
            return np.full(px.shape[1], np.nan)
        if self.held(q):
            b = int(self.basej[q])
            ref = self.last[:, b]
            rows = (self.mask[:, q] if self.avg == "members" else self.mask[:, min(self.b0 + 1, self.mask.shape[1] - 1)]) & (ref > 0)
            import world as _w
            okh = _w.counted(rows[:, None], px)
            return self.eq[b] * self.scale * _gl._mean_ratio(px, ref[:, None], okh)
        import world as _w
        ref = self.last[:, q - 1]                                     # each member's last close by the candle before
        okr = _w.counted(self.mask[:, q][:, None], px) & (ref > 0)[:, None]
        return self.eq[q - 1] * self.scale * _gl._mean_ratio(px, ref[:, None], okr)


_LINES = Memo(4)                                  # every lineage's line of a clustering: (grouping, averaging, parts, world, reach) -> lines()
_RANKS = Memo(16)                                 # their places by a line: (lines' key, the line) -> rank_table()


def lines(g, avg, parts=_c.SESSION):
    """EVERY LIFELONG CLUSTER'S LINE OF A CLUSTERING (2026-11-02, the universe a rank among them reads, the instruments a strategy trades):
    each lineage's own LineagePath (the one definition of its line, under the averaging) over cells sliced from ONE read of every member's
    candles - {ids, born, ended, starts, ends, L (its close: lineage x slot), Lo (its open)}, kept per (grouping, averaging, parts, world,
    reach, the market reply)."""
    cal = XT.Calendar.xnys()
    b = XT.reach(cal, XT.now_ns(), g["res"])
    read = _cells_read(g, b, parts)
    key = (sel.packed(g), _gl.check_avg(avg), tuple(parts), int(b)) + read
    hit = _LINES.get(key)
    if hit is not None:
        return hit
    import kept as KP
    stands = key[:4] + read[:1]                                                # what the store can no longer write: the market's reply moves once a minute, and only the clusters still alive read it
    path = _lines_path(stands) if TABLE_DIR is not None else None
    return KP.one(("lineage lines", key), path, lambda: _LINES.get(key), lambda step: _lines_made(g, avg, parts, b, key, stands, path, step),
                  "the lines of the lifelong clusters re-formed every %s" % XT.words(g["cadence"]))


def _lines_made(g, avg, parts, b, key, stands, path, step):
    """lines()' making, once on the machine (kept.one); step at each lineage. A KEPT LINE CONTINUES OVER THE CANDLES THE WORLD GAINS: the kept
    file holds where its lineages are the table's and its slots are the beginning of the slots read now (the same moments, in order) - its
    arrays continue to the slots read now and only the lines that can still change after its last slot are made again (A MOVED CANDLE UNDER
    WAY MOVES THE CLUSTERS ALIVE AT IT, NEVER THE 869 FROM THEIR FIRST CANDLE: only their members' candles are read for it); else every line
    is made whole. What is answered and kept is always over the slots read now, L, Lo, starts and ends of one width."""
    kept = _lines_load(path, stands) if path is not None else None
    T = table(g)
    lids = sorted(set().union(*[set(per) for per in T["periods"]]))

    def moving(kept_):
        """The lineages whose lines can still change after the kept slots: those alive, and those whose end lies after the kept slots' last
        end (a line has no value after its end); every one where nothing is kept."""
        if kept_ is None:
            return set(lids)
        last = int(np.max(kept_["ends"], initial=np.iinfo(np.int64).min))
        return {lid for lid in lids if T["ended"].get(lid) is None or int(T["ended"][lid]) > last}

    def read(lids_):
        """The slots read now and the cells of the members of `lids_` over them: (starts, ends, cells(ids))."""
        names = sorted(set().union(*[set(x["members"]) for per in T["periods"] for lid, x in per.items() if lid in lids_]))
        M = _members_matrix(names, g["res"], b, parts)
        st_, en_ = np.asarray(M.starts, dtype=np.int64), np.asarray(M.ends, dtype=np.int64)
        O, C = M.vals("o", 0, M.m), M.vals("c", 0, M.m)

        def cells_(ids):
            rows = [M.row[t] for t in ids if t in M.row]
            return st_, en_, O[rows], C[rows], [M.ids[r_] for r_ in rows]
        return st_, en_, cells_

    if kept is not None and kept["ids"] != lids:
        kept = None
    made = moving(kept)
    st, en, cells = read(made)
    w = 0 if kept is None else len(kept["starts"])
    if kept is not None and not (w <= len(st) and np.array_equal(kept["starts"], st[:w]) and np.array_equal(kept["ends"], en[:w])):
        kept, w = None, 0                                                      # the kept slots are not the beginning of those read now (a past candle moved, another cut): made whole
        made = moving(kept)
        st, en, cells = read(made)
    recipe = lambda lid: {"kind": "lineage", "set": g["set"], "as_of": int(b) // 1_000_000, "window": g["window"], "res": g["res"], "cadence": g["cadence"], "id": lid}
    L, Lo = np.full((len(lids), len(st)), np.nan), np.full((len(lids), len(st)), np.nan)
    born, ended = np.zeros(len(lids), dtype=np.int64), [None] * len(lids)
    if kept is not None:
        L[:, :w], Lo[:, :w] = kept["L"], kept["Lo"]                           # a line kept that cannot change: no value after its end
        born[:], ended[:] = kept["born"], kept["ended"]
    for i, lid in enumerate(lids):
        step(i, len(lids))
        if lid in made:
            P = LineagePath(LineageMembers(recipe(lid), b, parts, cells=cells), avg)
            L[i], Lo[i] = P.L, P.Lo
            born[i], ended[i] = P.born_at, P.ended_at
    out = {"ids": lids, "row": {t: i for i, t in enumerate(lids)}, "born": born, "ended": ended, "starts": st, "ends": en, "L": L, "Lo": Lo, "key": key}
    if path is not None and not (kept is not None and w == len(st)):
        _lines_save(path, stands, out)                                          # the file is written when its slots are not those read now: once per candle gained, never for a candle under way that moved
    return _LINES.put(key, out)


def _lines_path(key):
    """A LIFELONG CLUSTER'S LINES ARE KEPT ON DISK (2026-11-05, a real landing's first reads: 869 lines stepped again for every strategy over the clusters 5 to 17 s of a first reply): one file per the candles the store can no longer write and the code that makes them."""
    if "lines" not in _CODE:
        import kept as KP
        _CODE["lines"] = KP.code_id(lines, LineagePath, follow=True)
    return TABLE_DIR / ("lines_" + hashlib.sha1(repr((key, _CODE["lines"])).encode()).hexdigest()[:16] + ".npz")


def _lines_load(path, key):
    try:
        with np.load(path, allow_pickle=False) as z:
            said = json.loads(str(z["said"]))
            if said["key"] != repr(key):
                return None
            return {"ids": said["ids"], "row": {t: i for i, t in enumerate(said["ids"])}, "born": z["born"], "ended": said["ended"], "starts": z["starts"], "ends": z["ends"], "L": z["L"], "Lo": z["Lo"], "key": key}
    except (OSError, ValueError, KeyError, EOFError):
        return None


def _lines_save(path, key, out):
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = fileio.tmp_of(path)
    with open(tmp, "wb") as f:
        np.savez(f, said=json.dumps({"key": repr(key), "ids": out["ids"], "ended": out["ended"]}, default=int), born=out["born"], starts=out["starts"], ends=out["ends"], L=out["L"], Lo=out["Lo"])
    tmp.replace(path)


def _cells_read(g, b, parts):
    """WHAT THE LINES' CELLS ARE READ FROM (their key): the rig's hand matrix, else the set's candles the store can no longer write and who was in the set (world.set_id), and what the market's data
    reaches by b (candles.known_by: the slot under way's candles are the market reply's)."""
    if MATRIX is not None:
        return ("rig",)
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0])
    return (_world.set_id(_world.matrix(ds, g["set"], dq.FLOOR, g["res"], first, _world.final_cut(ds, first, g["res"], parts, int(b)), parts)), tuple(_c.known_by(b)))


KEY = sel.GROUP_SIGN                             # A LIFELONG CLUSTER AS AN INSTRUMENT is named by its lineage id behind the group sign


class Instruments(TL.Source):
    """THE LIFELONG CLUSTERS AS INSTRUMENTS (2026-11-02, a rule that trades them): a timeline source serving each lineage KEY + id as its own
    candles at its clustering's size - its open and its close (lineage.lines: following its line), no high, low or volume - from its first
    birth (born) to the re-forming that ended it, and its place among them by a line (rank~l(line) tagged with the instrument, the name a
    rule reads it by); every other name the inner source's."""

    def __init__(self, inner, g, avg, cal):
        self._in, self.g, self.avg, self.cal = inner, check(g), _gl.check_avg(avg), cal
        self.X = lines(self.g, self.avg)
        self._recs = {}
        self.keys = [KEY + lid for lid in self.X["ids"]]

    member_lines = True                                               # a rule's row on one of these reads a line of whole candles from its members (Sourced, tagged with the instrument)

    def _row(self, name):
        return self.X["row"].get(name[len(KEY):]) if isinstance(name, str) and name.startswith(KEY) else None

    def _line_on(self, name):
        """A line tagged with one of these instruments (a rank among them, a line of its members): (the line, the instrument) - served here as its values; else None."""
        if not isinstance(name, str):
            return None
        import group_facts as _gf
        import indicators as _ind
        name, _end = _gf.series_end(name)                            # a place read from the bottom: the same line, its other end
        base, tk, _sres = _ind.split_source(name)
        return (base, tk) if tk is not None and self._row(tk) is not None else None

    def rows(self, name):
        """What it serves for `name` (None: not its own) - an instrument's candles (its open and close where its line has a close), or its
        place among them by a line (rank~l(line) tagged with it: the place at each candle, None where it has none)."""
        import group_facts as _gf
        import indicators as _ind
        bare, end = _gf.series_end(name)
        base, tk, _sres = _ind.split_source(bare) if isinstance(bare, str) else (bare, None, None)
        if isinstance(bare, str) and _ind.LINEAGE_RANK in base and tk is not None and self._row(tk) is not None:
            T = rank_table(self.g, self.avg, base[len(_ind.LINEAGE_RANK):-1])
            i = T["row"][tk[len(KEY):]]
            return [{"t": int(t), "o": None, "h": None, "l": None, "c": (None if v != v else float(v)), "v": None, "vw": None, "n": None}
                    for t, v in zip(T["starts"].tolist(), T["rank" if end == "top" else "bottom"][i].tolist())]
        if end != "top":
            raise ValueError("only a rank is read from the bottom: %r" % (bare,))
        on = self._line_on(name)
        if on is not None:
            vals = member_line(self.g, on[1][len(KEY):], on[0], self.X, _c.SESSION)
            return [{"t": int(t), "o": None, "h": None, "l": None, "c": v, "v": None, "vw": None, "n": None} for t, v in zip(self.X["starts"].tolist(), vals)]
        i = self._row(name)
        if i is None:
            return None
        L, Lo = self.X["L"][i], self.X["Lo"][i]
        return [{"t": int(t), "o": (None if o != o else float(o)), "h": None, "l": None, "c": float(c), "v": None, "vw": None, "n": None}
                for t, o, c in zip(self.X["starts"].tolist(), Lo.tolist(), L.tolist()) if c == c]

    def records(self, name):
        if name in self._recs:
            return self._recs[name]
        rows = self.rows(name)
        if rows is None:
            return self._in.records(name)
        self._recs[name] = [_c.Rows.of(self.g["res"], rows, self.cal).named(name)]   # answers under the instrument it is read as (answered.line)
        return self._recs[name]

    def held(self, name, size, t0, t1):
        self.records(name)                                          # its own names are kept as it reads them: an instrument is no candle of the world's
        return None if name in self._recs else self._in.held(name, size, t0, t1)

    def born(self, name):
        i = self._row(name)
        return int(self.X["born"][i]) if i is not None else self._in.born(name)

    def ended(self, name):
        if self._line_on(name) is not None:
            return None
        i = self._row(name)
        if i is None:
            return self._in.ended(name)
        e = self.X["ended"][i]
        return None if e is None else int(e)                          # the re-forming that ended it

    def closes_only(self, name):
        if self._line_on(name) is not None:
            return True
        return False if self._row(name) is not None else self._in.closes_only(name)

    def latest(self):
        return self._in.latest()

    def horizon(self):
        return self._in.horizon()

    def first(self, name, size):
        return TL.Source.first(self, name, size) if (self._row(name) is not None or self._line_on(name) is not None) else self._in.first(name, size)

    def reach(self, name, k, size, t):
        return TL.Source.reach(self, name, k, size, t) if (self._row(name) is not None or self._line_on(name) is not None) else self._in.reach(name, k, size, t)


def member_line(g, lid, spec, X, parts):
    """A LINE A LIFELONG CLUSTER TAKES FROM ITS MEMBERS at its clustering's candles: group_line.taken, the reading its chart draws by, over its members in force from the kept table (its line's closes are not needed: a path per lineage cost minutes each, 2026-11-03). A value per candle, None where none."""
    T = table(g)
    ks = [k for k, per in enumerate(T["periods"]) if lid in per]
    pmems = [list(T["periods"][k][lid]["members"]) for k in ks]
    names = sorted(set().union(*[set(m_) for m_ in pmems]))
    mask = _in_force([int(T["births"][k]) for k in ks], pmems, T["ended"].get(lid), names, X["starts"], X["ends"])
    return _gl.taken(names, mask, X["starts"], spec, g["set"], g["res"], parts)


def rank_table(g, avg, spec, parts=_c.SESSION):
    """THE LIFELONG CLUSTERS' PLACES BY A LINE (for a strategy that buys and sells lifelong clusters - the QQQ / XLE leader made
    general): at each candle of the clustering's size the lineages alive then - born at or before its start, not ended by its end - ordered
    by the latest value of `spec` computed on each one's own line (its closes alone: indicators.line_values); a place is 1 + the count of
    larger values (equals share the better place: 1, 2, 2, 4), from the bottom 1 + the count of smaller (group_facts.place_among); NaN
    where a lineage is not alive or its line has no value. {ids, row, starts, ends, rank, bottom (lineage x slot)}."""
    import indicators as _ind
    spec = _ind.line_sized(spec, g["res"])                               # the line as the editor writes it (its rows name their candles): read at the clustering's own size, another refused by name (2026-11-03)
    X = lines(g, avg, parts)
    key = (X["key"], spec)                                              # kept by the lines it ranks
    hit = _RANKS.get(key)
    if hit is not None:
        return hit
    n, m = X["L"].shape
    V = np.full((n, m), np.nan)
    import rules as RL
    no = RL.rank_refusal(spec)
    if no:
        raise ValueError(no)
    own_line = RL.group_take(spec) == "line"                            # A GROUP TAKES A LINE BY WHAT IT MEASURES, IN THE ENGINE TOO (2026-11-03, R6: a rank by net flow was refused while the cluster's chart drew it): a line of prices its own line's, a line of whole candles its members'; one it cannot take refused by name
    for i in range(n):
        col = _ind.line_values(spec, X["L"][i].tolist()) if own_line else member_line(g, X["ids"][i], spec, X, parts)
        V[i] = [np.nan if v is None else float(v) for v in col]
    alive = X["starts"][None, :] >= X["born"][:, None]
    for i, e in enumerate(X["ended"]):
        if e is not None:
            alive[i, X["ends"] > int(e)] = False
    import group_facts as _gf
    R, B = np.full((n, m), np.nan), np.full((n, m), np.nan)
    for j in range(m):
        ok = alive[:, j] & ~np.isnan(V[:, j])
        if ok.any():
            R[ok, j] = _gf.place_among(V[ok, j])[0]                      # the one definition of a place, both ends of one line
            B[ok, j] = _gf.place_among(V[ok, j], end="bottom")[0]
    return _RANKS.put(key, {"ids": X["ids"], "row": X["row"], "starts": X["starts"], "ends": X["ends"], "rank": R, "bottom": B})


# ---------------------------------------------------------------- the rig ---
class _ToyInner:
    """The inner source a rig's Instruments never reads."""


def rig_matrix(ids, starts, ends, O, C, size, parts, b):
    """A RIG'S HAND MATRIX (MATRIX's answer): the named ids' opens O and closes C (name x slot, NaN no candle) over the slots begun before b, a
    world.Matrix as the world's read is - so its identity (world.set_id) is what every key built on it holds."""
    keep = np.asarray(starts, dtype=np.int64) < int(b)
    st_, en_ = np.asarray(starts, dtype=np.int64)[keep], np.asarray(ends, dtype=np.int64)[keep]
    cube = np.full((len(ids), len(st_), len(_world.FIELDS)), np.nan)
    cube[:, :, _world.FIELDS.index("o")] = np.asarray(O, dtype=np.float64)[:, keep]
    cube[:, :, _world.FIELDS.index("c")] = np.asarray(C, dtype=np.float64)[:, keep]
    return _world.Matrix("rig", 0.0, size, tuple(parts), int(st_[0]) if len(st_) else 0, int(b), list(ids), st_, en_, _world.FIELDS, cube, None, 0,
                         np.ones((len(ids), len(st_)), dtype=bool), np.arange(len(st_)), False)


def _selftest():
    global TREES, BIRTHS, MATRIX, TABLE_DIR, VERSION
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    # three periods of a cadence over eight candles of one unit (ns): births at the ends of candles 1, 4 and 6; the trees by hand -
    # period 1: X {A B C}, Y {D E}; period 2: X' {A B C F} continues X, Y' {D E} continues Y, Z {G H} born; period 3: X'' {A B} continues X
    # (the larger fragment keeps the seat), W {C F} born out of it, Y gone (ended at period 3's birth), Z' {G H} continues Z
    U = 1_000_000_000 * 86400
    st = np.arange(8, dtype=np.int64) * U
    en = st + U
    bs = [int(en[1]), int(en[4]), int(en[6])]
    # A NAME THAT LEFT THE SET (Q, clustered with X in period 2 and with G H in period 3 but in the set at neither birth) is in the tree's matrix and in no lineage
    mk = lambda key, circles: {"key": key, "inside": [t for m_ in circles for t in m_ if t != "Q"], "root": {"id": "r", "atoms": [], "children": [{"id": "r.%d" % i, "atoms": list(m_), "children": [], "topdv": m_[0]} for i, m_ in enumerate(circles)]}}
    trees = {bs[0]: mk("k1", [["A", "B", "C"], ["D", "E"]]), bs[1]: mk("k2", [["A", "B", "C", "F", "Q"], ["D", "E"], ["G", "H"]]), bs[2]: mk("k3", [["A", "B"], ["C", "F"], ["G", "H", "Q"]])}
    names8 = ["A", "B", "C", "D", "E", "F", "G", "H"]
    Cx = np.array([[10, 11, 12, 13, 14, 15, 16, 17], [20, 20, 22, 22, 24, 24, 26, 26], [30, 33, 30, 33, 30, 33, 30, 33], [5, 5, 5, 5, 5, 5, 5, 5],
                   [8, 8, 8, 8, 8, 8, 8, 8], [np.nan, np.nan, np.nan, 40, 44, 44, 48, 48], [1, 1, 1, 1, 1, 1, 1, 1], [2, 2, 2, 2, 2, 2, 2, 2]], dtype=float)
    TREES = lambda birth: trees.get(int(birth))
    BIRTHS = bs
    MATRIX = lambda ids, size, b, parts: rig_matrix(ids, st, en, Cx[[names8.index(t) for t in ids]], Cx[[names8.index(t) for t in ids]], size, parts, b)
    table_dir_was = TABLE_DIR
    TABLE_DIR = None
    try:
        _TABLES.clear()
        g = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}
        T = table(g)
        ids1 = sorted(T["periods"][0]); ids2 = sorted(T["periods"][1]); ids3 = sorted(T["periods"][2])
        X = [lid for lid in ids1 if T["periods"][0][lid]["members"] == ["A", "B", "C"]][0]
        Y = [lid for lid in ids1 if T["periods"][0][lid]["members"] == ["D", "E"]][0]
        Z = [lid for lid in ids2 if T["periods"][1][lid]["members"] == ["G", "H"]][0]
        W = [lid for lid in ids3 if T["periods"][2][lid]["members"] == ["C", "F"]][0]
        chk("THE LINEAGES: X continues through all three periods (A B C -> A B C F -> A B: the larger fragment keeps the seat), Y through two and ends at the third birth, Z born at the second, W born at the third out of X; the bearers A, D, G, C",
            X in ids2 and X in ids3 and T["periods"][1][X]["members"] == ["A", "B", "C", "F"] and T["periods"][2][X]["members"] == ["A", "B"]
            and Y in ids2 and Y not in ids3 and T["ended"][Y] == bs[2] and T["ended"][X] is None and T["born"][Z] == bs[1] and T["born"][W] == bs[2] and Z in ids3
            and T["names"][X] == "A" and T["names"][Y] == "D" and T["names"][Z] == "G" and T["names"][W] == "C" and len(ids1) == 2 and len(ids2) == 3 and len(ids3) == 3,
            (T["periods"], T["born"], T["ended"], T["names"]))
        import comove as _cm
        seam = all(rec["members"] == _cm.circle_names(trees[b_], set(trees[b_]["inside"]))[rec["node"]][1] for b_, per in zip(bs, T["periods"]) for rec in per.values())
        chk("ONE READING OF A CIRCLE'S NAMES: every period's members are the names its circle holds at the birth (comove.circle_names, the cluster recipe's and the map's own reading); Q, clustered but not in the set at either birth, is in no lineage",
            seam and not any("Q" in rec["members"] for per in T["periods"] for rec in per.values()), T["periods"])
        two = {"key": "k2", "root": {"id": "r", "atoms": [], "children": [{"id": "r.0", "atoms": ["P", "GONE"], "children": []}, {"id": "r.1", "atoms": ["D", "E"], "children": []}]}}
        _by2, mem2 = _nodes(two, {"P", "D", "E"})
        chk("FEWER THAN TWO NAMES HELD IS NO LINEAGE: a circle that clustered P and GONE, only P in the set at the birth, makes none; D E does",
            mem2 == {"r.1": ["D", "E"]}, mem2)
        other = "1M"                                                  # another cadence, re-forming at the first and third births alone
        BIRTHS = [bs[0], bs[2]]
        T2 = table(dict(g, cadence=other))
        BIRTHS = bs
        sets_ = lambda T_, b_: sorted(sorted(rec["members"]) for rec in T_["periods"][T_["births"].index(b_)].values())
        chk("A LINEAGE AT TWO CADENCES AGREES AT EVERY MOMENT BOTH RE-FORM: re-formed at the first and third births alone, the clusters in force at each are the same sets as re-formed at all three",
            T2["births"] == [bs[0], bs[2]] and all(sets_(T, b_) == sets_(T2, b_) for b_ in (bs[0], bs[2])), (T2["periods"], T["periods"]))
        al = alive(g, int(en[5]))
        chk("ALIVE AT A MOMENT: inside the second period X (4 names), Y, Z - largest first, each since its birth; before the first birth none",
            [a_["name"] for a_ in al] == ["A", "D", "G"] and al[0]["n"] == 4 and al[0]["since"] == bs[0] // 1_000_000 and al[2]["since"] == bs[1] // 1_000_000 and alive(g, int(en[0])) == [], al)
        now_was = XT.now_ns                                            # THE INSTANCE'S MOMENT BOUNDS EVERY READ: on a clock inside the second period, a moment past the third birth is now
        try:
            XT.now_ns = lambda: int(bs[1]) + 1
            past_now = (born_at(g, int(bs[2]) + 10 ** 12), born_at(g, int(bs[1]) + 1))
        finally:
            XT.now_ns = now_was
        chk("A MOMENT AFTER NOW IS NOW (born_at): on a clock inside the second period, the birth in force at a moment past the third birth is the second, as at now",
            past_now == (int(bs[1]), int(bs[1])), past_now)
        rX = {"kind": "lineage", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W", "id": X, "as_of": int(en[5]) // 1_000_000}
        chk("THE RECIPE: the members at its moment are the period's (A B C F inside the second period), the first birth is X's", members_at(rX) == ["A", "B", "C", "F"] and first_birth(rX) == bs[0], members_at(rX))
        # THE LAST MOMENT A LINEAGE LIVED, SEEN FROM A MOMENT (ms): Y ends at the third birth, so seen from after it Y is as of the millisecond before that birth
        # (members_at answers Y's last members there and refuses one millisecond later); X lives through all, so it is the moment itself; Y seen from inside its life is that
        # moment; W, born at the third birth, seen from before it is refused; an id not in the table is refused
        b_end = int(en[7]) // 1_000_000
        last_y = bs[2] // 1_000_000 - 1
        at_ = in_force_to(g, [X, Y, Z, W], b_end)
        inside_ = in_force_to(g, [X, Y], int(en[5]) // 1_000_000)
        refused_w = refused_id = False
        try:
            in_force_to(g, [W], int(en[5]) // 1_000_000)
        except ValueError:
            refused_w = True
        try:
            in_force_to(g, ["no|such"], b_end)
        except ValueError:
            refused_id = True
        rY0 = dict(rX, id=Y)
        refused_after = False
        try:
            members_at(dict(rY0, as_of=last_y + 1))
        except ValueError:
            refused_after = True
        chk("THE LAST MOMENT A LINEAGE LIVED: Y seen from after its end is the millisecond before the birth that ended it - members_at answers Y's last members (D E) there and refuses one millisecond later; X is the moment itself; Y seen from inside its life is that moment; W seen from before its birth, and an id not in the table, are refused",
            at_ == {X: b_end, Y: last_y, Z: b_end, W: b_end} and members_at(dict(rY0, as_of=at_[Y])) == ["D", "E"] and refused_after
            and inside_ == {X: int(en[5]) // 1_000_000, Y: int(en[5]) // 1_000_000} and refused_w and refused_id, (at_, inside_, refused_w, refused_id, refused_after))
        P = LineagePath(LineageMembers(rX, int(en[7]), _c.SESSION), "rebal")
        # by hand: the step into candle j is the mean of close / previous close over the members in force when candle j began (the last birth at or before its start)
        # candles 0-1: period 1's members A B C (the past before the birth with the first members); the birth candle is 1 (ends at bs[0]) -> 100 there
        # candles 2, 3, 4: period 1 (candle 4 ends AT bs[1]: the members chosen at that close take effect from candle 5, which begins there); candles 5, 6: period 2 (A B C F); candle 7 (begins at bs[2]): period 3 (A B)
        def step(j, mem):
            r = [Cx[names8.index(t), j] / Cx[names8.index(t), j - 1] for t in mem if Cx[names8.index(t), j] > 0 and Cx[names8.index(t), j - 1] > 0]
            return float(np.mean(r)) if len(r) >= 2 else None
        hand = [None] * 8
        lvl = 100.0
        hand[1] = 100.0
        mem_of = lambda j: ["A", "B", "C"] if st[j] < bs[1] else (["A", "B", "C", "F"] if st[j] < bs[2] else ["A", "B"])
        for j in range(2, 8):
            s_ = step(j, mem_of(j))
            lvl = lvl * s_ if s_ is not None else lvl
            hand[j] = lvl
        s1 = step(1, ["A", "B", "C"])
        hand[0] = 100.0 / s1
        okL = all(abs(P.L[j] - hand[j]) < 1e-9 for j in range(8))
        chk("THE CHAINED LINE: 100 at the birth candle; each step the mean of close / previous close over the members in force when the candle began - the first members before the birth and through the candle ending at the second birth, A B C F from the candle beginning there (F priced from its first candle), A B from the candle beginning at the third birth; a member not priced on both sides of a step is left out of it; A based at its birth close on 100, F - first priced after the birth - at its first close on the line there",
            okL and P.b0 == 1 and abs(P.mref[P.row["A"]] - 100.0) < 1e-12 and P.mbase[P.row["A"]] == 11 and P.mbase[P.row["F"]] == 40 and P.mref[P.row["F"]] == P.L[3], (P.L.tolist(), hand))
        # THE KEPT TABLE READ WHOLE (2026-10-31): what the table read (world.set_id's form: a string, the key's own) and a real file
        import scratch
        from pathlib import Path
        counts = {"key": 0, "tree": 0}
        sk0, tr0 = globals()["_struct_key"], globals()["_tree"]
        globals()["_struct_key"] = lambda g_, b_: (counts.__setitem__("key", counts["key"] + 1), sk0(g_, b_))[1]
        globals()["_tree"] = lambda g_, b_: (counts.__setitem__("tree", counts["tree"] + 1), tr0(g_, b_))[1]
        TABLE_DIR = Path(scratch.folder(prefix="orchard-lineage-"))
        VERSION = lambda: "the set's read"
        try:
            _TABLES.clear()
            Tw = table(g)
            k_first, t_first = counts["key"], counts["tree"]
            _TABLES.clear(); counts.update(key=0, tree=0)
            Tr = table(g)
            k_back, t_back = counts["key"], counts["tree"]
            VERSION = lambda: "the set's read, moved"             # the set's candles moved; nothing in them that the trees read
            _TABLES.clear(); counts.update(key=0, tree=0)
            Tm = table(g)
            k_moved, t_moved = counts["key"], counts["tree"]
        finally:
            globals()["_struct_key"], globals()["_tree"] = sk0, tr0
            VERSION = None
            TABLE_DIR = None
            _TABLES.clear()
        chk("THE KEPT TABLE READ WHOLE: what the table read, the table written to a file - read back by a process that forgot it, nothing keyed and nothing built (the read through JSON equals the set's); the set's read moved, every birth keyed again and no tree built where its key stands; the same periods every time",
            k_first == len(bs) and t_first == len(bs) and k_back == 0 and t_back == 0 and k_moved == len(bs) and t_moved == 0
            and Tr["periods"] == Tw["periods"] and Tm["periods"] == Tw["periods"], (k_first, t_first, k_back, t_back, k_moved, t_moved))
        rY = dict(rX, id=Y)
        # THE AVERAGING (2026-11-02), by hand on the same eight candles: rebalanced when its members change - equal at the line's first base
        # (candle 0: A B C), held, set equal again at the close before each new period (candle 4: A B C F; candle 6: A B); bought and held -
        # A B C bought at the birth's close (candle 1), held through every re-forming
        col = lambda t: Cx[names8.index(t)]
        held_ = lambda mem, b, j: float(np.mean([col(t)[j] / col(t)[b] for t in mem if col(t)[b] > 0]))
        em = [100.0] + [100.0 * held_(["A", "B", "C"], 0, j) for j in range(1, 5)]
        em += [em[4] * held_(["A", "B", "C", "F"], 4, j) for j in (5, 6)]
        em += [em[6] * held_(["A", "B"], 6, 7)]
        want_m = [100.0 * v / em[1] for v in em]
        PM = LineagePath(LineageMembers(rX, int(en[7]), _c.SESSION), "members")
        want_h = [hand[0] if hand[0] is not None else None, 100.0] + [100.0 * held_(["A", "B", "C"], 1, j) for j in range(2, 8)]
        PH = LineagePath(LineageMembers(rX, int(en[7]), _c.SESSION), "hold")
        near = lambda a_, b_: all((x_ is None and y_ != y_) or (x_ is not None and y_ == y_ and abs(x_ - y_) < 1e-9) for x_, y_ in zip(a_, b_))
        chk("THE AVERAGING, BY HAND: rebalanced when its members change - equal at candle 0 over A B C, held; equal again at candle 4's close over A B C F and at candle 6's over A B; 100 at the birth (candle 1)",
            near(want_m, PM.L.tolist()) and PM.held(5) and int(PM.basej[5]) == 4 and int(PM.basej[7]) == 6, (want_m, PM.L.tolist()))
        chk("THE AVERAGING, BY HAND: bought and held - A B C at the birth's close, held through both re-formings (C kept after it left); the rebalanced past before the birth",
            near(want_h[1:], PH.L.tolist()[1:]) and not PH.held(1) and PH.held(2), (want_h, PH.L.tolist()))
        try:
            LineagePath(LineageMembers(rX, int(en[7]), _c.SESSION), True)
            refused = False
        except ValueError:
            refused = True
        chk("THE AVERAGING IS ONE OF THREE: a yes / no for it refused by name", refused)
        # A LIFELONG CLUSTER'S OPEN (2026-11-02), by hand on the rig (its opens equal its closes): rebalanced each candle the open of
        # candle 5 is the level at 4 times the mean of open 5 / close 4 over A B C F; when its members change, the open of candle 7 is the
        # level at its base (candle 6) times the mean of open 7 / close 6 over A B; bought and held, the open of candle 3 is 100 times the
        # mean of open 3 / close 1 over A B C
        mo = lambda mem, j_, b_: float(np.mean([col(t)[j_] / col(t)[b_] for t in mem if col(t)[b_] > 0]))
        PRb = LineagePath(LineageMembers(rX, int(en[7]), _c.SESSION), "rebal")
        open_ok = (abs(PRb.Lo[5] - PRb.L[4] * mo(["A", "B", "C", "F"], 5, 4)) < 1e-9 and abs(PM.Lo[7] - PM.L[6] * mo(["A", "B"], 7, 6)) < 1e-9
                   and abs(PH.Lo[3] - 100.0 * mo(["A", "B", "C"], 3, 1)) < 1e-9 and np.isnan(PRb.Lo[0]))
        chk("A LIFELONG CLUSTER'S OPEN, BY HAND: following the line from the close before at the members' opens - rebalanced at candle 5, held from candle 6's close at 7, bought and held from the birth at 3; none before a level",
            open_ok, (PRb.Lo.tolist(), PM.Lo.tolist(), PH.Lo.tolist()))
        PY = LineagePath(LineageMembers(rY, int(en[7]), _c.SESSION), "rebal")
        _LINES.clear()
        _RANKS.clear()
        import scratch
        was_dir, TABLE_DIR = TABLE_DIR, Path(scratch.folder(prefix="orchard-lines-"))
        XK1 = lines(g, "rebal", _c.SESSION)
        _LINES.clear()
        made_lines, was_init = [], LineagePath.__init__
        LineagePath.__init__ = lambda self, *a_, **k_: (made_lines.append(1), was_init(self, *a_, **k_))[1]
        XK2 = lines(g, "rebal", _c.SESSION)
        alive_n = len(made_lines)
        made_lines.clear()
        _CODE["lines"], code_was = "another code", _CODE["lines"]
        _LINES.clear()
        XK3 = lines(g, "rebal", _c.SESSION)
        whole_n = len(made_lines)
        _CODE["lines"] = code_was
        ended_ids = [lid_ for lid_ in XK1["ids"] if table(g)["ended"].get(lid_) is not None]
        chk("THE LINES ARE KEPT ON DISK: with the memory gone (another process, or four other clusterings since) only the clusters still alive are stepped, the same numbers; another code steps its own whole", alive_n == len(XK1["ids"]) - len(ended_ids) and whole_n == len(XK1["ids"]) > 0 and bool(ended_ids) and XK2["ids"] == XK1["ids"]
            and XK2["ended"] == XK1["ended"] and np.array_equal(XK2["L"], XK1["L"], equal_nan=True) and np.array_equal(XK2["Lo"], XK1["Lo"], equal_nan=True) and np.array_equal(XK2["born"], XK1["born"]) and XK3["ids"] == XK1["ids"], (alive_n, whole_n, len(XK1["ids"]), len(ended_ids)))
        cells_was, read_was = MATRIX, globals()["_cells_read"]

        def moved_cells(ids, res, b_, parts_):                                 # the candle under way moved: the last slot's numbers, nothing the store can no longer write
            st_, en_, O_, C_, nm_ = _gl._cells_of(cells_was(ids, res, b_, parts_))
            O_, C_ = np.array(O_, dtype=np.float64), np.array(C_, dtype=np.float64)
            O_[:, -1], C_[:, -1] = O_[:, -1] * 1.5, C_[:, -1] * 2.0
            return rig_matrix(nm_, st_, en_, O_, C_, res, parts_, b_)
        MATRIX = moved_cells
        globals()["_cells_read"] = lambda g_, b_, parts_: ("rig", "the market's reply moved")
        made_lines.clear()
        _LINES.clear()
        XK4 = lines(g, "rebal", _c.SESSION)
        stepped_n = len(made_lines)
        was_dir_2, TABLE_DIR = TABLE_DIR, None
        _LINES.clear()
        XK5 = lines(g, "rebal", _c.SESSION)
        TABLE_DIR = was_dir_2
        MATRIX, globals()["_cells_read"] = cells_was, read_was
        LineagePath.__init__ = was_init
        chk("A CANDLE UNDER WAY THAT MOVES: only the clusters still alive are stepped, and the lines are exactly those stepped whole from every first candle", stepped_n == alive_n and np.array_equal(XK4["L"], XK5["L"], equal_nan=True) and np.array_equal(XK4["Lo"], XK5["Lo"], equal_nan=True) and not np.array_equal(XK4["L"], XK1["L"], equal_nan=True), (stepped_n, alive_n))
        # A KEPT LINE CONTINUES OVER THE CANDLES THE WORLD GAINS: the lines kept over the first k slots, then the cells answer more slots
        # (the market's data reached past a slot's end) under the same key - the kept arrays continue to the slots read now
        def first_slots(k_, moved=False):
            def cells_k(ids, res, b_, parts_):
                st_, en_, O_, C_, nm_ = _gl._cells_of(cells_was(ids, res, b_, parts_))
                st_, en_ = st_[:k_].copy(), en_[:k_].copy()
                if moved:
                    st_[0] += U // 2                                           # a past candle's start moved: the kept slots are not the beginning of these
                return rig_matrix(nm_, st_, en_, O_[:, :k_], C_[:, :k_], res, parts_, b_)
            return cells_k

        def whole_over(cells_k):                                               # the lines made whole over these cells, kept in no file
            global MATRIX, TABLE_DIR
            MATRIX, dir_ = cells_k, TABLE_DIR
            TABLE_DIR = None
            _LINES.clear()
            try:
                return lines(g, "rebal", _c.SESSION)
            finally:
                TABLE_DIR = dir_

        def over(k_from, k_to, moved=False):
            """The lines kept over the first k_from slots, then read over k_to: (the answer or the error's words, the paths stepped, the file's width after, the file rewritten, the whole making over k_to)."""
            global MATRIX, TABLE_DIR
            TABLE_DIR = Path(scratch.folder(prefix="orchard-lines-wide-"))
            try:
                MATRIX = first_slots(k_from)
                _LINES.clear()
                lines(g, "rebal", _c.SESSION)
                f_ = next(TABLE_DIR.glob("lines_*.npz"))
                bytes_was = f_.read_bytes()
                MATRIX = first_slots(k_to, moved)
                _LINES.clear()
                made_lines.clear()
                LineagePath.__init__ = lambda self, *a_, **k__: (made_lines.append(1), was_init(self, *a_, **k__))[1]
                try:
                    got_ = lines(g, "rebal", _c.SESSION)
                except Exception as ex_:
                    got_ = "%s: %s" % (type(ex_).__name__, ex_)
                finally:
                    LineagePath.__init__ = was_init
                stepped_ = len(made_lines)
                with np.load(f_, allow_pickle=False) as z_:
                    width_ = z_["L"].shape[1]
                return got_, stepped_, width_, f_.read_bytes() != bytes_was, whole_over(first_slots(k_to, moved))
            finally:
                MATRIX = cells_was
                TABLE_DIR = was_dir_2
                _LINES.clear()

        def same(A_, B_):
            return (not isinstance(A_, str) and A_["ids"] == B_["ids"] and A_["ended"] == B_["ended"] and np.array_equal(A_["born"], B_["born"]) and np.array_equal(A_["starts"], B_["starts"])
                    and np.array_equal(A_["ends"], B_["ends"]) and A_["L"].shape == A_["Lo"].shape == (len(A_["ids"]), len(A_["starts"]))
                    and np.array_equal(A_["L"], B_["L"], equal_nan=True) and np.array_equal(A_["Lo"], B_["Lo"], equal_nan=True))
        n_all = len(XK1["ids"])
        row_Y = XK1["row"][Y]
        g1, s1_, w1_, re1, wh1 = over(7, 8)
        chk("A KEPT LINE CONTINUES OVER A CANDLE THE WORLD GAINS: kept over 7 slots, the cells answering 8 under the same key - no error, every array 8 wide, each line equal to the line made whole over the 8 to the digit, Y (ended inside the kept slots) no value in the new one, only the clusters still alive stepped, the kept file now 8 wide",
            same(g1, wh1) and np.isnan(g1["L"][row_Y, 7]) and not np.isnan(g1["L"][row_Y, 6]) and s1_ == alive_n and w1_ == 8 and re1, g1 if isinstance(g1, str) else (s1_, alive_n, w1_, re1))
        g3, s3_, w3_, re3, wh3 = over(5, 8)
        chk("...three candles gained at once (kept over 5 slots, read over 8): the same rule - each line equal to the line made whole over the 8, Y (ended after the kept slots: its end at the close of slot 6) stepped again with the clusters alive, the kept file now 8 wide",
            same(g3, wh3) and not np.isnan(g3["L"][row_Y, 6]) and s3_ == alive_n + 1 and w3_ == 8 and re3, g3 if isinstance(g3, str) else (s3_, alive_n, w3_, re3))
        g0, s0_, w0_, re0, wh0 = over(8, 8)
        chk("...none gained (kept over 8, read over 8): the file read, only the clusters still alive stepped, the file not written again, equal to the line made whole",
            same(g0, wh0) and s0_ == alive_n and w0_ == 8 and not re0, g0 if isinstance(g0, str) else (s0_, alive_n, w0_, re0))
        gm, sm_, wm_, rem, whm = over(7, 8, moved=True)
        chk("A KEPT FILE WHOSE SLOTS ARE NOT THE BEGINNING OF THOSE READ NOW (a past candle's start moved): made whole, every lineage stepped, equal to a fresh making, the file now the new slots'",
            same(gm, whm) and sm_ == n_all and wm_ == 8 and rem and np.array_equal(gm["starts"], first_slots(8, True)(["A"], g["res"], int(en[7]), _c.SESSION).starts), gm if isinstance(gm, str) else (sm_, n_all, wm_, rem))
        chk("THE SEAM OF THE TWO PATHS: continued after a gain (one candle: the 3 lines alive of 4 stepped, the kept row of the ended one taken; three candles: all 4 can still change) equals made whole after it (every lineage stepped), array for array - ids, births, ends, slots, closes, opens",
            same(g1, wh1) and same(g3, wh3) and s1_ == n_all - 1 and s3_ == n_all, (s1_, s3_, n_all))
        TABLE_DIR = was_dir
        _LINES.clear()
        XL = lines(g, "rebal", _c.SESSION)
        same_lines = all(np.array_equal(XL["L"][XL["row"][lid_]], LineagePath(LineageMembers(dict(rX, id=lid_), int(en[7]), _c.SESSION), "rebal").L, equal_nan=True) for lid_ in XL["ids"])
        XR = rank_table(g, "rebal", "ret:1", _c.SESSION)
        XRs = rank_table(g, "rebal", "ret:1~s/%s" % g["res"], _c.SESSION)   # THE LINE AS THE EDITOR WRITES IT (2026-11-03): its rows name their candles - at the clustering's own size it reads the same table
        sized_bad = []
        import candle_strategy as _cs
        other_ = [s_ for s_ in _cs.finer_first(XT.Calendar.xnys(), {g["res"], XT.size_named(1, "week"), XT.size_named(1, "day")}) if s_ != g["res"]][0]   # a size that is not the clustering's, whichever the clustering's is
        for bad_ in ("close", "ret:1~s/%s" % other_, "ret:1~sSPY@2018-01-02", "close~s/%s~/~sma:3~sSPY@2018-01-02" % g["res"]):
            try:
                rank_table(g, "rebal", bad_, _c.SESSION)
                sized_bad.append(False)
            except ValueError:
                sized_bad.append(True)
        import indicators as _ind
        tagged_ = "rank~l(close~s/%s~/~sma:3~s/%s)~s/%s" % (g["res"], g["res"], g["res"])            # the row as the editor writes it: the rank at the row's size, each side of its line at its own
        own_tag = _ind.split_source(tagged_) == ("rank~l(close~s/%s~/~sma:3~s/%s)" % (g["res"], g["res"]), None, g["res"])   # the spec's own tag is the one outside its parentheses
        _of_was = _gl.taken
        asked_ = []
        try:
            def _hand(names_, mask_, st_, sp_, set_, size_, parts_):
                asked_.append((tuple(names_), sp_, set_, size_))
                return np.array([float(mask_[:, k_].sum()) if mask_[:, k_].any() else np.nan for k_ in range(mask_.shape[1])])   # the count of its members in force: a number by hand, per lineage per candle
            _gl.taken = _hand
            _RANKS.clear()
            XF = rank_table(g, "rebal", "sum:2(flow)", _c.SESSION)
            alive_j = [lid_ for lid_ in XL["ids"] if XF["rank"][XL["row"][lid_], -1] == XF["rank"][XL["row"][lid_], -1]]
            count_j = {lid_: len(T["periods"][-1][lid_]["members"]) for lid_ in alive_j}
            flow_ok = bool(asked_) and all(a_[1] == "sum:2(flow)" and a_[3] == g["res"] for a_ in asked_) and len(alive_j) >= 2 and all(XF["rank"][XL["row"][lid_], -1] == 1 + sum(1 for o_ in alive_j if count_j[o_] > count_j[lid_]) for lid_ in alive_j)
            SR = Instruments(_ToyInner(), g, "rebal", XT.Calendar.xnys())
            on_ = "sum:2(flow)~s" + KEY + XL["ids"][0]
            rows_ = SR.rows(on_)
            line_ok = len(rows_) == len(XL["starts"]) and any(r_["c"] is not None for r_ in rows_) and SR.closes_only(on_) is True and SR.ended(on_) is None and SR.rows(KEY + XL["ids"][0]) is not None
            try:
                rank_table(g, "rebal", "atr:14", _c.SESSION)
                atr_ok = False
            except ValueError as ex_:
                atr_ok = "price" in str(ex_)
        finally:
            _gl.taken = _of_was
            _RANKS.clear()
        chk("A GROUP TAKES A LINE BY WHAT IT MEASURES, IN THE ENGINE TOO: a rank by a line of whole candles reads each lineage's members in force through group_line.taken (the chart's reading); an instrument serves the same line to a rule's row, its values as closes; a line measured in a price refused by name", flow_ok and line_ok and atr_ok, (flow_ok, line_ok, atr_ok, asked_[:2]))
        chk("A LINE AS THE EDITOR WRITES IT: close at the clustering's own size ranks as close does (one table); another size, another security, a ratio's side on another security refused by name; the rank's own source tag is the one outside its parentheses, the sides' stay theirs",
            XRs is XR and all(sized_bad) and own_tag, (XRs is XR, sized_bad, _ind.split_source(tagged_)))

        def places(j_):
            al = []
            for lid_ in XL["ids"]:
                i_ = XL["row"][lid_]
                v_ = XL["L"][i_, j_] / XL["L"][i_, j_ - 1] - 1
                if XL["born"][i_] <= st[j_] and (XL["ended"][i_] is None or en[j_] <= XL["ended"][i_]) and v_ == v_:
                    al.append((lid_, v_))
            return {lid_: 1 + sum(1 for _o, w_ in al if w_ > v_) for lid_, v_ in al}

        def got(j_):
            return {lid_: XR["rank"][XR["row"][lid_], j_] for lid_ in XR["ids"] if XR["rank"][XR["row"][lid_], j_] == XR["rank"][XR["row"][lid_], j_]}
        chk("THE LIFELONG CLUSTERS AS A UNIVERSE (2026-11-02): every lineage's line from one read is its own LineagePath, row for row; their places by the line at a candle - the lineages alive then (born, not ended) ordered by it, 1 the largest - by hand at candles 3 and 7",
            same_lines and len(XL["ids"]) >= 3 and got(7) == places(7) and got(3) == places(3) and len(got(7)) >= 2 and len(got(3)) >= 1, (same_lines, got(7), places(7), got(3), places(3)))
        # THE LIFELONG CLUSTERS AS INSTRUMENTS (2026-11-02): each lineage served under its key as its own candles - its open (Lo) and close
        # (its line) where the line has a close -, its place by a line under rank~l(line) tagged with it, its birth and end; a name not its
        # own the inner source's; the tag's grammar reads a group as an instrument
        import indicators as _ind
        INS = Instruments(TL.TapeSource({}), g, "rebal", XT.Calendar.xnys())
        rows_ok = all(INS.rows(KEY + lid_) == [{"t": int(st[j_]), "o": (None if XL["Lo"][XL["row"][lid_], j_] != XL["Lo"][XL["row"][lid_], j_] else float(XL["Lo"][XL["row"][lid_], j_])), "h": None, "l": None,
                                                "c": float(XL["L"][XL["row"][lid_], j_]), "v": None, "vw": None, "n": None} for j_ in range(len(st)) if XL["L"][XL["row"][lid_], j_] == XL["L"][XL["row"][lid_], j_]]
                      for lid_ in XL["ids"])
        rk_ok = all([r_["c"] for r_ in INS.rows("rank~l(ret:1)~s" + KEY + lid_)] == [None if v_ != v_ else float(v_) for v_ in XR["rank"][XR["row"][lid_]].tolist()] for lid_ in XL["ids"])
        lid0 = XL["ids"][0]
        life_ok = all(INS.born(KEY + lid_) == int(XL["born"][XL["row"][lid_]]) and INS.ended(KEY + lid_) == XL["ended"][XL["row"][lid_]] for lid_ in XL["ids"]) and INS.ended("rank~l(close)~s" + KEY + lid0) is None and INS.ended("A") is None and INS.rows("A") is None
        tag_ok = _ind.split_source("rank~l(close~%~sma:50)~s" + KEY + lid0) == ("rank~l(close~%~sma:50)", KEY + lid0, None) and _ind.split_source("sma:5~s" + KEY + lid0 + "/1W") == ("sma:5", KEY + lid0, "1W")
        chk("THE LIFELONG CLUSTERS AS INSTRUMENTS: each served as its own candles (its open and its line's close where it has one), its place by a line tagged with it, its birth and the re-forming that ended it; another name the inner source's; the source tag reads a group as an instrument (the inner ~sma of a distance is no tag)",
            rows_ok and rk_ok and life_ok and tag_ok and any(XL["ended"][i_] is not None for i_ in range(len(XL["ids"]))), (rows_ok, rk_ok, life_ok, tag_ok))
        chk("A LINEAGE THAT ENDED: Y's line stops at the birth that ended it - a value at the candle ending there, none after", not np.isnan(PY.L[6]) and np.isnan(PY.L[7]) and PY.ended_at == bs[2], PY.L.tolist())
        nmX, mkX = P.members_at(P.starts, P.ends)
        nmY, mkY = PY.members_at(PY.starts, PY.ends)
        chk("THE MEMBERS IN FORCE AT A CANDLE (2026-11-02): at the line's own candles members_at is the line's own mask - X through its three periods, Y with nothing after the birth that ended it",
            nmX == list(P.names) and np.array_equal(mkX, P.mask) and nmY == list(PY.names) and np.array_equal(mkY, PY.mask) and not mkY[:, 7].any(), (mkX.astype(int).tolist(), mkY.astype(int).tolist()))
        def nested(order):                                            # one period: S held by an outer lineage of five names and by an inner one of two inside it, the table listing them in `order`
            per = {"o": {"members": ["P", "Q", "R", "S", "U"]}, "i": {"members": ["S", "V"]}}
            Tn = {"births": [int(st[0])], "periods": [{k_: per[k_] for k_ in order}], "names": {"o": "P", "i": "V"}, "born": {"o": int(st[0]), "i": int(st[0])}}
            stub = type("Stub", (), {})()
            stub._T, stub.starts, stub.names, stub.mask = Tn, st[:2], ["S"], np.zeros((1, 2), dtype=bool)
            return LineageMembers.held_by(stub, [0, 1])
        nw1, ni1 = nested(["o", "i"])
        nw2, ni2 = nested(["i", "o"])
        chk("A NAME INSIDE NESTED CLUSTERS IS SAID BY THE INNERMOST ONE THAT HELD IT: S, out of force, held in one period by a lineage of five names and one of two inside it - the two-name one in its own words whichever order the table lists them in",
            nw1 == nw2 and len(nw1) == 1 and nw1[0].startswith("V cluster · 2 names") and ni1.tolist() == ni2.tolist() == [[0, 0]], (nw1, nw2))
        # A HEADER SAYS WHOSE MEMBERS IT NAMES AND AS OF WHEN: X re-formed exactly at the cursor (the third birth), the data reaching the
        # candle ending there (candles 0-6) - no candle begins at or after it, so none can draw the period born there
        rC = dict(rX, as_of=bs[2] // 1_000_000)
        MC = LineageMembers(rC, int(en[6]), _c.SESSION)                # the hand matrix holds the slots begun before b, as the world's read does
        MF = LineageMembers(rC, int(en[7]), _c.SESSION)
        col = lambda M_, j_: sorted(t for i_, t in enumerate(M_.names) if M_.mask[i_, j_])
        seam = all(sorted(t for t in MC.at(int(MC.starts[j]))[1] if t in MC.row) == col(MC, j) for j in range(len(MC.starts)))   # every candle: the moment rule at its start is the panes' mask
        heads = all(members_at(dict(rX, as_of=int(MC.starts[j]) // 1_000_000)) == MC.at(int(MC.starts[j]))[1] for j in range(len(MC.starts)) if int(MC.starts[j]) >= bs[0])   # the header's reading (selection.members) at each candle's start is the same period
        cur = MC.at(bs[2]) == (bs[2], ["A", "B"]) and members_at(rC) == ["A", "B"] and col(MC, len(MC.starts) - 1) == ["A", "B", "C", "F"]
        said = MC.unshown(bs[2]) == {"at": bs[2], "left": ["C", "F"], "joined": []} and MC.unshown(int(en[5])) is None and MF.unshown(bs[2]) is None
        chk("A HEADER SAYS WHOSE MEMBERS IT NAMES AND AS OF WHEN; A CHANGE NO CANDLE HAS SHOWN YET IS SAID: X re-formed exactly at the cursor with the data to the candle ending there - the header (the members at the cursor) A B, the last candle's A B C F, the change said: C and F left at that birth; at every candle the moment rule at its start is the panes' own mask and the header's reading; a cursor a candle earlier, or a candle beginning at the birth, says nothing",
            seam and heads and cur and said, (seam, heads, MC.at(bs[2]), MC.unshown(bs[2]), MC.unshown(int(en[5])), MF.unshown(bs[2])))
        # A LINEAGE'S MEMBERS ARE KEPT BY WHAT THEY READ, ONE KEY RULE: the hand matrix read and keyed as the world's (world.set_id) - asked
        # again over a matrix read again with no cell moved, nothing made; A's candle moved, made again; F's (a member of X's second period
        # alone, asked in the third) moved, made again; the table's own read moved, made again
        cx_was = Cx.copy()
        reads_m = []
        mx_was = MATRIX
        MATRIX = lambda ids, size, b, parts: (reads_m.append(1), mx_was(ids, size, b, parts))[1]

        def ask_m():
            _gl._kept_members(members_read(rX, int(en[7]), _c.SESSION))   # group_line.members_of's door, over this module's read
            return len(_gl._MEMBERS)
        try:
            _gl._MEMBERS.clear()
            first_m = ask_m()
            again_m = ask_m() - first_m
            read_again = len(reads_m) >= 2
            Cx[names8.index("A"), 5] = Cx[names8.index("A"), 5] + 1.0
            moved_a = ask_m() - first_m - again_m
            Cx[names8.index("F"), 4] = Cx[names8.index("F"), 4] + 1.0
            moved_f = ask_m() - first_m - again_m - moved_a
            VERSION = lambda: "the table's read moved"
            moved_t = ask_m() - first_m - again_m - moved_a - moved_f
        finally:
            Cx[:] = cx_was
            MATRIX, VERSION = mx_was, None
            _gl._MEMBERS.clear()
            _TABLES.clear()
        chk("A LINEAGE'S MEMBERS ARE KEPT BY WHAT THEY READ, ONE KEY RULE: made once (%d); read again with no cell moved: %d made again; a member's candle moved: %d; a member of another period's candle moved: %d; the table's own read moved: %d"
            % (first_m, again_m, moved_a, moved_f, moved_t), first_m == 1 and read_again and again_m == 0 and moved_a == 1 and moved_f == 1 and moved_t == 1, (first_m, again_m, moved_a, moved_f, moved_t))
        kept_ok, kept_err = False, None
        try:                                                          # A LINEAGE'S PATH IS A PATH (2026-11-01): kept by the lines' memo as any path - weighed by its bytes
            _gl._PATHS.put(("rig", "lineage"), P)
            kept_ok = isinstance(P, _gl.Path) and _gl._PATHS.get(("rig", "lineage")) is P and P.nbytes > int(P.C.nbytes)
        except Exception as e_k:
            kept_err = e_k
        finally:
            _gl._PATHS.clear()
        was_code, was_dir = _table_code(), TABLE_DIR
        TABLE_DIR = Path("a rig's folder")
        p_a = _path_of(g)
        _CODE["code"] = "another code"
        p_b = _path_of(g)
        _CODE["code"] = was_code
        same = _path_of(g) == p_a
        TABLE_DIR = was_dir
        chk("A LINEAGE TABLE IS KEPT BY THE CODE THAT MADE IT: another code another file, side by side", p_a != p_b and same and len(was_code) == 32)
        chk("A LINEAGE'S PATH IS A PATH: kept by the lines' memo as any path, weighed by its bytes (a copy of the shape without them answered every lineage line 500)", kept_ok, kept_err)
        last = {"A": 18.0, "B": 26.0, "C": 34.0, "F": 48.0}
        inside = P.inside(7, np.array([[last[t]] for t in P.names]))   # X's names alone (A B C F): the path's rows
        want = P.L[6] * np.mean([18.0 / Cx[0, 6], 26.0 / Cx[1, 6]])
        chk("INSIDE THE CANDLE UNDER WAY: the level at the last ended candle times the mean of last price / that close over the period's members (A B in the third period, C's price ignored)", abs(float(inside[0]) - want) < 1e-9, (inside, want))
    finally:
        TREES = None; BIRTHS = None; MATRIX = None
        _TABLES.clear()
        TABLE_DIR = table_dir_was
    # THE WALKER OWNS ITS HELPERS: hand helpers (each answers a line after a pause and writes its priority class beside it; one dies at its second line)
    import scratch
    import procs as _procs
    import env as _env
    hd = scratch.folder()
    helper = ("import sys, os, time, json; sys.path.insert(0, %r); import env\n"
              "die = os.path.exists(os.path.join(%r, 'die')) and not os.path.exists(os.path.join(%r, 'died'))\n"
              "open(os.path.join(%r, 'died'), 'w').close() if die else None\n"
              "open(os.path.join(%r, str(os.getpid())), 'w').write(str(env.priority_class()) if os.name == 'nt' else '0')\n"
              "for k, line in enumerate(sys.stdin):\n"
              "    if die and k == 1:\n"
              "        os._exit(1)\n"
              "    time.sleep(json.loads(line)['s'])\n"
              "    print('a line that is no answer'); print('TREE ' + line.strip(), flush=True)\n") % ((os.path.dirname(os.path.abspath(__file__)),) + (hd,) * 4)
    Ahead.CMD = [sys.executable, "-c", helper]
    stood = os.environ.get("ORCHARD_PRIORITY")
    os.environ["ORCHARD_PRIORITY"] = _env.FOREGROUND                  # a walker that answers the user: its helpers stand below it all the same
    cores = os.cpu_count() or 1
    T_ = __import__("time")
    try:
        ah = Ahead([(b, {"b": b, "s": 0.2}) for b in range(5000)])            # A WALKER FAR FASTER THAN ITS HELPERS: it waits at every birth
        b = 0
        while b < 5000 and len(ah.procs) < cores:
            ah.wait(b, lambda: None)
            b += 1
        for _k in range(3 * cores):                                           # hungry on: no further than the cores
            ah.wait(b, lambda: None)
            b += 1
        T_.sleep(0.5)
        whole = [q for p in ah.procs for q in _procs.tree(_procs.of(p.pid))]   # each helper and what it started (a venv's python.exe starts the interpreter as its child)
        classes = [open(os.path.join(hd, f)).read() for f in os.listdir(hd) if f.isdigit()]
        ah.stop()
        chk("THE HELPERS' COUNT FOLLOWS THE WALK: a walker far faster than its helpers grows them one at a time, each after every one before it delivered, to the machine's cores and no further; each below normal under a walker of the user's; stopped, none runs",
            len(ah.procs) == cores and all(ah.done[k].is_set() for k in range(b)) and len(classes) == cores and all(c in ("16384", "0") for c in classes) and whole and not _procs.alive(whole),
            (len(ah.procs), cores, b, classes[:3]))
        seen = set(os.listdir(hd))
        os.environ["ORCHARD_PRIORITY"] = _env.SESSION                     # a session's walker: its helpers are a session's own, never the landing's
        ah = Ahead([(0, {"b": 0, "s": 0.05})])
        ah.wait(0, lambda: None)
        T_.sleep(0.5)
        ah.stop()
        under = [open(os.path.join(hd, f)).read() for f in os.listdir(hd) if f.isdigit() and f not in seen]
        os.environ["ORCHARD_PRIORITY"] = _env.FOREGROUND
        chk("...A SESSION'S WALKER'S HELPERS ARE A SESSION'S OWN: they stand at the idle class, never above the walker", under and all(c in ("64", "0") for c in under), under)
        ah = Ahead([(b, {"b": b, "s": 0.05}) for b in range(8)])               # A WALKER SLOWER THAN ONE HELPER: the trees wait for it
        for b in range(8):
            ah.wait(b, lambda: None)
            T_.sleep(0.4)
        ah.stop()
        chk("...a walker slower than one helper ends with one: the trees wait for it, and a start-up is not hunger", len(ah.procs) == 1 and all(ah.done[k].is_set() for k in range(8)), len(ah.procs))
        ah = Ahead([(b, {"b": b, "s": 0.3}) for b in range(20)])
        ah.reach(15)                                                          # the walker found births 0..14 kept and walked past them
        ah.wait(15, lambda: None)
        made_ = sum(ah.delivered.values())
        ah.stop()
        chk("...a birth the walker has passed is none of a helper's work: only the births from where it stands are made", made_ <= 3, made_)
        ah = Ahead([(b, {"b": b, "s": 30}) for b in range(6)])
        T_.sleep(1.0)                                                         # the helper up and inside its first tree
        pids = [q for p in ah.procs for q in _procs.tree(_procs.of(p.pid))]
        t0 = T_.time()
        ah.stop()
        ah.wait(5, lambda: None)
        chk("...a walk stopped mid-way (its helper inside a 30 s tree) leaves no helper running, and nothing waits on a birth no helper holds",
            pids and not _procs.alive(pids) and T_.time() - t0 < 10, T_.time() - t0)
        open(os.path.join(hd, "die"), "w").close()
        ah = Ahead([(b, {"b": b, "s": 0.05}) for b in range(8)])
        for b in range(8):
            ah.wait(b, lambda: None)
        ah.stop()
        chk("...a helper that ends hands its birth and every one after it to the walker: every wait returns", all(ah.done[b].is_set() for b in range(8)))
        Ahead.CMD = [sys.executable, "-c", "import sys; sys.stderr.write('no route to a tree here\\n'); sys.exit(3)"]   # A HELPER WHOSE COMMAND FAILS AT ONCE
        said_f = os.path.join(hd, "stderr.txt")
        sys.stderr.flush()
        fd2 = os.dup(2)
        was_err = sys.stderr
        with open(said_f, "w") as f_:
            os.dup2(f_.fileno(), 2)                                           # the walker's stderr, where its helpers' goes too
            sys.stderr = os.fdopen(os.dup(2), "w")
            try:
                ah = Ahead([(b, {"b": b, "s": 0.05}) for b in range(4)])
                for b in range(4):
                    ah.wait(b, lambda: None)
                ah.stop()
            finally:
                sys.stderr.flush()
                sys.stderr.close()
                sys.stderr = was_err
                os.dup2(fd2, 2)
                os.close(fd2)
        said_t = open(said_f).read()
        chk("...A HELPER THAT ENDS ON ITS OWN IS SAID: its words where the walker's stderr goes, its exit code logged, and the walk goes on",
            all(ah.done[b].is_set() for b in range(4)) and "no route to a tree here" in said_t and "ended unasked, exit code 3" in said_t, said_t)
    finally:
        Ahead.CMD = None
        if stood is None:
            os.environ.pop("ORCHARD_PRIORITY", None)
        else:
            os.environ["ORCHARD_PRIORITY"] = stood
    print("lineage: ALL PASS" if not fails else "lineage: %d FAILED" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
