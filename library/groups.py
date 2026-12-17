"""GROUPS - THE GROUP A NAME BELONGS TO, AT EVERY CANDLE (a condition's subject is a ticker, the ticker's basket or
the ticker's cluster; the treemap's own controls define a basket or a cluster: basket = the treemap's RANKED BOX, cluster = a
box of the treemap's "all clusters" grouping, a group's series = the group as it stands now, looked back). A GROUPING is the treemap's
grouping without its moment - a recipe, never a list:

  cluster  {"g": "cluster", "set": kind, "window": n, "res": size}  - the co-move tree over the window of n candles of `res` ending at the
           candle's end (its last candle as it stands there - comove.Struct, the structure the pane shows); the name's group = the node
           that holds it innermost, with every name that circle holds (comove.circle_names, circle_parents); a name among the root's own atoms, or outside the set that
           day, or priced too thinly for the window's gate, has no group
  basket   {"g": "basket", "set": kind, "line": spec, "res": size, "per": N}  - the set's members on the candle's trading day, ordered by
           the line's value at the last candle of `res` ended by the candle's end (facts.table: the line on each member's own candles,
           highest first, ties in the table's order), cut every N names (the treemap's ranked baskets, rankN: the top N one box, the next
           N another, the last taking what is left); a member without a value has no group
  sector   {"g": "sector", "set": kind}  - the set's members on the candle's trading day, by their sector (the world's record)
  super    {"g": "super", "set": kind, "window": n, "res": size}  - SUPERCLUSTERS (names that have never separated, treated as
           fixed): the names that sat in the same TOP-LEVEL circle (the circle under the root) of the cluster
           grouping's tree at every measured slot of the cut so far - the running refinement of the trees' partitions (_super): a set can
           only split, never gain; a name the tree does not place at a slot (outside the set, loose at the root, unmeasured) is NOT PLACED
           there - no information; a set of one is no group; the table carries `since` (name x slot: the slot a name's set became itself)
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
import hashlib
import re
import os
import sys
import threading

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
from memo import Memo
import fileio
import selection as sel
from paths import kept_dir
from pathlib import Path

GROUPINGS = ("cluster", "basket", "sector", "super")
MATRIX = None                                     # rigs only: a matrix built in memory in place of the world's (world.matrix)
TREE = None                                       # rigs only: (ends[j], ids) -> a tree (comove.hand_tree) or None, in place of the co-move tree
SECTORS = None                                    # rigs only: {id: sector} in place of the world's records
_TABLES = Memo(8)                                 # the groupings' tables kept in memory per process (the newest) (memo.py: the request threads share it)
TABLE_DIR = kept_dir("groups")                       # A DERIVATION CARRIES THE INPUTS IT WAS MADE FROM, SLOT BY SLOT (2026-10-29): a table on disk with its per-slot keys and running state, resumed from the first slot whose inputs changed; the rigs point it at a folder of their own, or None
_MARKS_CALLS = 0                                  # the rigs count the slots whose marks were computed (a resumed table computes only the changed ones)
_PERSIST_RIG = False                              # a rig's hand matrix never writes a table under the live folder unless the rig asks (its own folder)
def check(g):
    if not isinstance(g, dict) or g.get("g") not in GROUPINGS:
        raise ValueError("a grouping is one of %s: %r" % (", ".join(GROUPINGS), g))
    need = {"cluster": ("set", "window", "res"), "basket": ("set", "line", "res", "per"), "sector": ("set",), "super": ("set", "window", "res")}[g["g"]]
    missing = [k for k in need if g.get(k) in (None, "")]
    if missing:
        raise ValueError("a %s grouping names %s: %r" % (g["g"], ", ".join(missing), g))
    if g["set"] not in dq.UNIVERSES:
        raise ValueError("a grouping's set is one of the treemap's universes %s: %r" % (", ".join(dq.UNIVERSES), g["set"]))
    if g["g"] in ("cluster", "super") and not (g["window"] == "all" or (isinstance(g["window"], int) and g["window"] >= 2)):   # all = THE LIFELONG WINDOW (2026-10-30): every candle known at the slot
        raise ValueError("a %s grouping's window is a count of candles (2 or more), or all: %r" % (g["g"], g["window"]))
    if g["g"] == "basket" and not (isinstance(g["per"], int) and g["per"] >= 1):
        raise ValueError("a basket grouping's per is a count of names a box holds (1 or more): %r" % (g["per"],))
    if g["g"] in ("cluster", "basket", "super"):
        XT.size_of(g["res"])                                                  # a candle size, or refused naming it
    if g["g"] == "basket" and "$" in g["line"]:                               # A BASKET'S LINE NAMING A SAVED LINE (2026-11-04): the grouping is what it reads now, its tables kept by that (indicators.resolve)
        import indicators as I
        g = dict(g, line=I.resolve(g["line"]))
    if g["g"] == "basket":                                                    # A RANKED BOX IS A RANK (2026-11-04): it reads what has no scale
        import rules as _rl
        no = _rl.rank_refusal(g["line"])
        if no:
            raise ValueError(no)
    if g["g"] == "cluster" and g.get("cadence") not in (None, ""):
        no = XT.cadence_refused(XT.Calendar.xnys(), str(g["res"]), str(g["cadence"]))   # THE CLUSTERING IN FORCE AT A MOMENT (2026-10-30): a cadence, a size of its own - the tree re-formed at the close of each of its slots; never finer than the clustering's candles
        if no:
            raise ValueError(no)
    return g


def tag(g):
    return "~g" + sel.packed(check(g))


_TAG = re.compile(r"~g[A-Za-z0-9_\-]+")


def tags_resolved(spec):
    """A SPEC WITH ITS GROUPINGS AS THEY READ NOW (2026-11-04): a tag whose recipe's line names a saved line, written again with that line expanded (check),
    so what is kept under this spec moves with the definition; any other tag stands as it was written."""
    def one(m):
        g = sel.unpacked(m.group(0)[2:])
        return tag(g) if isinstance(g, dict) and "$" in str(g.get("line") or "") else m.group(0)
    return _TAG.sub(one, spec)


def of_tag(t):
    if not isinstance(t, str) or not t.startswith("~g"):
        raise ValueError("a group tag is ~g<recipe>: %r" % (t,))
    return check(sel.unpacked(t[2:]))


def _innermost(tree, inside):
    """{name: the circle whose own names hold it} over a tree and the names in its set at its moment (comove.circle_names, the one owner; the
    root holds no group), and which circle is inside which (comove.circle_parents)."""
    import comove as cm
    rid = tree["root"]["id"]
    inner = {t: nid for nid, (own, _whole) in cm.circle_names(tree, inside).items() if nid != rid for t in own}
    return inner, cm.circle_parents(tree), rid


def _circles(tree, inside, order):
    """THE GROUP A GROUPING GIVES A NAME AT A MOMENT IS THE INNERMOST CIRCLE THAT HOLDS IT THERE, WITH EVERY NAME THAT CIRCLE HOLDS - the owner's
    answer written down: ({name: the label of its innermost circle}, [each label's parent label, -1 for a circle under the root]); every circle
    holding a name is labelled - its own and each one above it under the root - in the order of `order`, a name's own circle first. A
    circle holds the names whose innermost circle is it or one inside it (held_at): circle_names' every name, the rig asserts it."""
    inner, par, rid = _innermost(tree, inside)
    lab, parent, out = {}, [], {}
    for t in order:
        if t not in inner:
            continue
        chain, x = [], inner[t]
        while x != rid:
            chain.append(x)
            x = par[x]
        for x in chain:
            if x not in lab:
                lab[x] = len(lab)
                parent.append(-1)
        for a, b in zip(chain, chain[1:]):
            parent[lab[a]] = lab[b]
        out[t] = lab[inner[t]]
    import comove as cm
    whole = cm.circle_names(tree, inside)
    below = {x: set() for x in lab}
    for t, k in out.items():                                                 # what the stored form says each circle holds: its names and those of the circles inside it
        x = inner[t]
        while x != rid:
            below[x].add(t)
            x = par[x]
    for x in lab:
        if below[x] != set(t for t in whole[x][1] if t in out):
            raise RuntimeError("the group table and comove.circle_names disagree on the names circle %s holds" % x)
    return out, parent


def held_at(G, j):
    """THE NAMES EACH GROUP HOLDS AT SLOT j: [the rows of label k] - every name whose own group is k or a circle inside it (comove.circle_names:
    a circle holds every name under it). A grouping that nests nothing (a sector, a ranked box, a supercluster) holds exactly the names labelled k."""
    col, par, K = G["group"][:, j], G["parent"][j], G["count"][j]
    key = (col.tobytes(), tuple(par))                                     # KEPT BY WHAT IT READS: the slots of one period read one answer (a circle's names change only at its births)
    hit = G["_held"].get(key)
    if hit is not None:
        return hit
    rows, labs = [], []
    c, i = col.copy(), np.arange(len(col))
    while True:
        on = c >= 0
        if not on.any():
            break
        rows.append(i[on])
        labs.append(c[on])
        c = np.where(on, np.asarray(par, dtype=np.int64)[np.maximum(c, 0)] if len(par) else -1, -1)
    r = np.concatenate(rows) if rows else np.zeros(0, dtype=np.int64)
    lb = np.concatenate(labs) if labs else np.zeros(0, dtype=np.int64)
    order = np.lexsort((r, lb))
    r, lb = r[order], lb[order]
    cut = np.searchsorted(lb, np.arange(K + 1))
    hit = [r[cut[k]:cut[k + 1]] for k in range(K)]
    G["_held"][key] = hit
    return hit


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


def _win_n(g, k):
    """THE WINDOW AS A COUNT OF THE CLUSTERING'S CANDLES, with k of them ended: its count, or - the lifelong window, all - every one of the k;
    never more than have ended. k is a count of the clustering's own candles (_behind), never a slot index of another cut."""
    return k if g["window"] == "all" else min(int(g["window"]), k)


def _behind(g, M, j):
    """THE CLUSTERING'S CANDLES BEHIND SLOT j: those of its size ended by the slot's end, counted from the data's first - the clustering's
    candle holding the cut's first moment (a day's candle begins at its midnight, before a finer cut's first slot), or the first begun after
    it - the calendar's count at every cut; at the clustering's own cut it is j + 1."""
    cal, parts = XT.Calendar.xnys(), getattr(M, "parts", _c.SESSION)
    last = XT.ended_by(cal, int(M.ends[j]), g["res"], parts)
    if last is None:
        return 0
    held = XT.slot_at(cal, int(M.starts[0]), g["res"], parts)
    return XT.count(cal, int(held[0]) if held is not None else int(M.starts[0]), int(last[1]), g["res"], parts)


def _tree_known(g, M, j):
    """THE FLOOR, ONE RULE AT EVERY CUT: a tree is known at slot j only when the window's returns behind the slot's end - min(window, k) - 1,
    k the clustering's candles ended by it (_behind) - reach the correlation's floor; below it no tree, and no structure is asked (before
    the first candle closes the world holds nothing). The tree (_tree_at) and its key (_slot_keys) read this one rule."""
    import comove as cm
    return _win_n(g, _behind(g, M, j)) - 1 >= cm.CMV_MIN_OVERLAP


def _slot_key(g, M, j):
    """THE STRUCTURE'S KEY AT SLOT j, FROM THE TABLE'S OWN MATRIX (2026-10-29): the window of the grouping's candles ended by the slot,
    one candle before it for the first return, its rows the names in the set on any of those candles, its closes masked by membership -
    the bytes comove.Struct hashes - without building the world at the slot (the rig and the live check prove it equal to Struct.key).
    Before the data holds a whole window the structure's first column is empty, as the structure reads it (the lifelong window always)."""
    win = _win_n(g, j + 1)                                                  # the key reads the cut's own slots as the clustering's candles: j + 1 of them by the slot
    jA = max(0, j - win)
    member = np.asarray(M.member[:, jA:j + 1], dtype=bool)
    rows = np.nonzero(member.any(axis=1))[0]
    ids = [M.ids[i] for i in rows]
    closes = np.asarray(M.vals("c", jA, j + 1), dtype=np.float64)[rows]
    if j - win < 0:
        closes = np.concatenate([np.full((len(rows), 1), np.nan), closes], axis=1)
    h = hashlib.sha1(np.ascontiguousarray(closes).tobytes())
    h.update("|".join(ids).encode())
    return "%s|%r|%s|%s|%s|%s" % (g["set"], float(dq.FLOOR), g["res"], g["window"], XT.wall(int(M.ends[j])), h.hexdigest()[:16])   # the window as the structure's key names it: its count, or all


def _born_slot(g, M, j):
    """THE SLOT WHOSE TREE IS IN FORCE AT SLOT j (2026-10-30, the cadence): j itself without a cadence; with one, the last slot of the cut
    ended by the end of the last cadence slot ended by slot j's end - the tree re-formed at that close stands until the next closes; -1
    before any cadence slot has closed (no clustering is in force yet)."""
    cad = g.get("cadence")
    if not cad:
        return j
    slot = XT.ended_by(XT.Calendar.xnys(), int(M.ends[j]), cad, getattr(M, "parts", _c.SESSION))
    if slot is None:
        return -1
    return int(np.searchsorted(np.asarray(M.ends, dtype=np.int64), int(slot[1]), side="right")) - 1


def _tree_at(g, M, j):
    """THE TREE IN FORCE AT SLOT j: the tree over the window ending at the slot's end - with a cadence, at the end of the slot whose tree is in
    force (_born_slot) - from the caches by the slot's key when the cut's slots are the window's candles (no world built), else through the
    structure at the slot; built only when no cache holds it. None at a slot with too few returns behind it (the cut's first candles), or
    before any cadence slot has closed: no tree is known there. What a grouping reads of it is comove's (circle_names, circle_parents)."""
    global _MARKS_CALLS
    _MARKS_CALLS += 1
    ids = list(M.ids)
    j = _born_slot(g, M, j)
    if j < 0:
        return None
    if TREE is not None:
        return TREE(int(M.ends[j]), ids)
    if not _tree_known(g, M, j):                                      # THE FLOOR, before the choice of where the tree comes from, at every cut
        return None
    import comove as cm
    if getattr(M, "size", None) == g["res"]:
        tree = cm.cached_tree(_slot_key(g, M, j))
        if tree is not None:
            return tree
    return cm.world_tree(cm.Struct(g["set"], dq.FLOOR, g["res"], g["window"], int(M.ends[j])))


def _candle_ids(g, M):
    """WHAT EACH CANDLE A TABLE'S KEYS READ IS (2026-11-04: 16.7 s for a window whose trees were all made): a digest of every name's close on it and who was in the set, kept beside the
    keys, so that a cell moved re-hashes only the slots whose window holds it. None for a table whose keys read no candle (its slots are not the tree's candles)."""
    if TREE is None and getattr(M, "size", None) != g["res"]:
        return None
    closes, member = np.asarray(M.vals("c", 0, M.m), dtype=np.float64), np.asarray(M.member, dtype=bool)
    return [hashlib.blake2b(closes[:, j].tobytes() + member[:, j].tobytes(), digest_size=8).hexdigest() for j in range(M.m)]


def _slot_keys(g, M, start=0, kept=None, candles=None):
    """Every slot's input key from the slot `start`: the structure's key (or 'none' where no tree is known), and the day's membership of the set. Slots of one period share their tree's key, hashed once;
    a key is the window's closes over every name, so one whose candles (`candles`) are those the table `kept` read stands as it was kept, hashed not at all."""
    import derivations as _dv
    out = []
    member = np.asarray(M.member, dtype=bool)
    keys_of = {}
    was = (kept or {}).get("candles")
    moved = np.cumsum([j >= len(was) or candles[j] != was[j] for j in range(M.m)]) if was and candles else None   # how many of them moved up to each slot

    def key_at(jb, win):
        if jb not in keys_of:
            a = max(0, jb - win)
            held = moved is not None and moved[jb] == (moved[a - 1] if a else 0)
            keys_of[jb] = kept["keys"][jb].rsplit("|m", 1)[0] if held else _slot_key(g, M, jb)
        return keys_of[jb]
    for j in range(int(start), M.m):
        _dv.count(j - int(start), M.m - int(start))
        jb = _born_slot(g, M, j)                                                # the slot whose tree is in force here (j itself without a cadence): slots of one period share their key
        win = _win_n(g, max(jb, 0) + 1)
        if jb < 0:
            sk = "none"
        elif TREE is not None:
            sk = key_at(jb, win)                                                # a rig's hand trees stand at every slot: the key is the hand matrix's content
        elif not _tree_known(g, M, jb):
            sk = "none"                                                         # the one floor (_tree_known): no tree is known there
        elif getattr(M, "size", None) == g["res"]:
            sk = key_at(jb, win)
        else:
            sk = "slot|%d" % int(M.ends[jb])
        out.append(sk + "|m" + hashlib.sha1(member[:, j].tobytes()).hexdigest()[:12])
    return out


def _table_code():
    """The code a group table is made by: this module and the recipes': what it reads of a tree is kept by the tree's own identity (comove.wtree)."""
    if "code" not in _CODE:
        import kept as KP
        _CODE["code"] = KP.code_id(sys.modules[__name__], sel)
    return _CODE["code"]


_CODE = {}


def _table_path(g, size, parts):
    return TABLE_DIR / ("table_" + hashlib.sha1((sel.packed(g) + "|" + str(size) + "|" + repr(tuple(parts)) + "|" + _table_code()).encode()).hexdigest()[:16])


def _table_load(path, ids, starts):
    """The kept table whose names and slots prefix are this matrix's, or None."""
    try:
        if not (path.with_suffix(".json").exists() and path.with_suffix(".npz").exists()):
            return None
        meta = fileio.read_json(path.with_suffix(".json"))
        if meta.get("ids") != list(ids):
            return None
        z = np.load(str(path.with_suffix(".npz")))
        st = z["starts"]
        if len(st) > len(starts) or not np.array_equal(st, np.asarray(starts)[:len(st)]):
            return None
        return {"keys": meta["keys"], "candles": meta.get("candles"), "read": meta.get("read"), "read_k": meta.get("read_k"), "group": z["group"], "parent": z["parent"] if "parent" in z else None, "since": z["since"] if "since" in z else None, "cls": z["cls"] if "cls" in z else None,
                "born": z["born"] if "born" in z else None, "fresh": z["fresh"] if "fresh" in z else None}
    except Exception:
        return None


_PAD = -2                                         # a kept table's parent row past the slot's own labels


def _padded(parent):
    """The parents of every slot as one array (slot x the most labels of a slot), each row past its labels _PAD."""
    out = np.full((len(parent), max([len(p) for p in parent] + [1])), _PAD, dtype=np.int32)
    for j, p in enumerate(parent):
        out[j, :len(p)] = p
    return out


def _table_save(path, ids, starts, keys, candles, arrays, read, read_k):
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = fileio.tmp_of(path)
    with open(tmp, "wb") as f:
        np.savez(f, starts=np.asarray(starts, dtype=np.int64), **{k: v for k, v in arrays.items() if v is not None})
    fileio.replace(tmp, path.with_suffix(".npz"))
    fileio.write_json(path.with_suffix(".json"), {"ids": list(ids), "keys": list(keys), "candles": candles, "read": read, "read_k": read_k, "written": XT.now_ns() // 1_000_000})


def _cluster(g, M, kept=None, keys=None):
    """(group: name x slot, the label of the innermost circle holding the name; parent: per slot, each label's parent label) - the tree in force
    at each slot (_born_slot), its circles made of the names in the set at the tree's moment (comove.circle_names: a name that left the set is
    in no circle a person can hold)."""
    out = np.full((M.n, M.m), -1, dtype=np.int32)
    parent = [[] for _ in range(M.m)]
    ids = list(M.ids)
    row = {t: i for i, t in enumerate(ids)}
    member = np.asarray(M.member, dtype=bool)
    import derivations as _dv
    for j in range(M.m):
        _dv.count(j, M.m)                                                     # the walk's own number, and the asking job's cancellation ends it here
        if kept is not None and j < len(kept["keys"]) and kept["keys"][j] == keys[j]:   # the slot's inputs unchanged: its groups are the kept table's
            out[:, j] = kept["group"][:, j]
            parent[j] = [int(x) for x in kept["parent"][j] if x != _PAD]
            continue
        tree = _tree_at(g, M, j)
        if tree is None:
            continue
        jb = _born_slot(g, M, j)
        inside = {t for i, t in enumerate(ids) if member[i, jb]}             # the names in the set at the tree's moment
        lab, par = _circles(tree, inside, ids)
        for t, k in lab.items():
            i = row.get(t)
            if i is not None:
                out[i, j] = k
        parent[j] = par
    return out, parent


def _super(g, M, kept=None, keys=None):
    """SUPERCLUSTERS (names that have never separated over the history, treated as fixed;
    together = the same top-level circle; a later listing never joins an older set):
    at every slot, the names whose MARKS agree at every measured slot of the cut so far. A slot is measured when its tree names a circle
    (the cut's first candles, with too few returns behind them, are not: nothing is known there, nothing changes). At a measured slot a
    name's mark is its top-level circle, or NOT PLACED - outside the set that day, among the root's own atoms, or too thin to measure: no
    information about whom it moved with, one mark shared by all the unplaced (2026-10-29, after the live data: GOOG and GOOGL were both
    loose at the root on 2026-01-13 - the tree makes no circle of a lone pair - and had never moved apart; "loose = alone" had parted them).
    So two names unplaced together stay a set, names listed later may form a set of their own, and none of them joins an older set, whose
    history it has not shared; a name unplaced while its mates sit in a circle is apart from them. The sets are the classes of the running
    refinement (class at j = (class at j-1, mark at j)): a set can only split as the candles pass, never gain; a split ends it and its parts
    live on. A set is born at its last split or, for names that had not shared a circle since then, when they first do (a set unplaced for
    a slot keeps its birth). Returns (group: the set's label at the slot, -1 where the name is in no placed set of two or more; since: the
    slot the name's set became itself, -1 where it has no group; cls / born / fresh: the running state after every slot - a kept table
    resumes from the first slot whose inputs changed, with the state before it)."""
    import derivations as _dv
    n, m = M.n, M.m
    ids = list(M.ids)
    member = np.asarray(M.member, dtype=bool)
    out = np.full((n, m), -1, dtype=np.int32)
    since = np.full((n, m), -1, dtype=np.int32)
    cls_h = np.full((n, m), -1, dtype=np.int32)                              # the running class after every slot (-1 before the first measured slot)
    born_h = np.zeros((n, m), dtype=np.int32)
    fresh_h = np.ones((n, m), dtype=bool)
    cls = None                                                                # the running class of every name, None before the first measured slot
    born = np.zeros(n, dtype=np.int32)                                        # the slot each name's set became itself
    fresh = [True] * n                                                        # the name's class has not shared a circle since its birth
    NONE = ("none",)
    j0 = 0
    if kept is not None and kept["cls"] is not None and keys is not None:
        while j0 < min(m, len(kept["keys"])) and kept["keys"][j0] == keys[j0]:
            j0 += 1
        if j0 > 0:                                                            # the slots before j0 are the kept table's; the state before j0 resumes the walk
            out[:, :j0] = kept["group"][:, :j0]; since[:, :j0] = kept["since"][:, :j0]
            cls_h[:, :j0] = kept["cls"][:, :j0]; born_h[:, :j0] = kept["born"][:, :j0]; fresh_h[:, :j0] = kept["fresh"][:, :j0]
            if (cls_h[:, j0 - 1] >= 0).any():
                cls = [int(x) for x in cls_h[:, j0 - 1]]
            born = born_h[:, j0 - 1].copy()
            fresh = [bool(x) for x in fresh_h[:, j0 - 1]]
    for j in range(j0, m):
        _dv.count(j - j0, m - j0)                                             # the walk's own number (a pass below it does not speak for the ask), and the asking job's cancellation ends it here
        tree = _tree_at(g, M, j)
        top = {}
        if tree is not None:                                                  # each name's own circle lifted to the circle under the root (comove: circle_names, circle_parents)
            inner, par, rid = _innermost(tree, set(ids))
            for t, x in inner.items():
                while par[x] != rid:
                    x = par[x]
                top[t] = x
        if top:
            marks = [("c", top[t]) if (member[i, j] and t in top) else NONE for i, t in enumerate(ids)]
            prev = cls if cls is not None else [0] * n
            table, new = {}, [0] * n
            for i in range(n):
                new[i] = table.setdefault((prev[i], marks[i]), len(table))
            if cls is None:
                born[:] = j
            else:
                kids = {}
                for i in range(n):
                    kids.setdefault(prev[i], set()).add(new[i])
                for i in range(n):
                    if len(kids[prev[i]]) > 1:                                # the class parted here: every part is born now
                        born[i] = j
                        fresh[i] = True
            cls = new
            size = {}
            for i in range(n):
                size[new[i]] = size.get(new[i], 0) + 1
            lab = {}
            for i in range(n):
                if marks[i] is NONE:
                    continue
                if fresh[i]:                                                  # the first circle shared since the birth: born now (names absent together before it)
                    born[i] = j
                    fresh[i] = False
                if size[new[i]] >= 2:
                    out[i, j] = lab.setdefault(new[i], len(lab))
                    since[i, j] = born[i]
        if cls is not None:
            cls_h[:, j] = cls
        born_h[:, j] = born
        fresh_h[:, j] = fresh
    return out, since, cls_h, born_h, fresh_h


def sets_at(g, as_of, parts=_c.SESSION):
    """THE SETS AS OF A MOMENT (epoch ns), for the treemap (/superclusters): [{members, since}] at the last slot of the grouping's own
    candles begun before it (a cursor at a slot's start reads the sets as of that end) - read from its table cut at its clustering's
    candles, so the window is that many slots - the members leader first (the largest dollar volume over the grouping's window ending at
    the slot: the circles' naming law), `since` the start of the slot the set became itself (epoch ms: its day's label), the largest set
    first, ties by leader. [] where no set stands."""
    import world as W
    G = table(g, g["res"], parts)
    j = int(np.searchsorted(G["starts"], int(as_of), side="left")) - 1
    if j < 0:
        return []
    grp = G["group"][:, j]
    labels = sorted(set(int(k) for k in grp if k >= 0))
    if not labels:
        return []
    j0 = max(0, j - _win_n(g, j + 1) + 1)                                  # the window at the slot: its count, or every candle to it (all) - the table's slots are the clustering's candles, j + 1 of them by the slot
    M = (MATRIX or W.matrix)(dq._load(), g["set"], dq.FLOOR, G["size"], int(G["starts"][j0]), int(G["ends"][j]), parts)
    dollars = np.nansum(np.asarray(M.vals("v", 0, M.m), dtype=float) * np.asarray(M.vals("vw", 0, M.m), dtype=float), axis=1)
    dv = {t: float(dollars[i]) for i, t in enumerate(M.ids)}
    out = []
    for k in labels:
        rows = [int(i) for i in held_at(G, j)[k]]
        mem = sorted((G["ids"][i] for i in rows), key=lambda t: (-dv.get(t, 0.0), t))
        out.append({"members": mem, "since": int(G["starts"][int(G["since"][rows[0], j])]) // 1_000_000})
    out.sort(key=lambda x: (-len(x["members"]), x["members"][0]))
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
    reach = XT.reach(XT.Calendar.xnys(), XT.now_ns(), size)   # the moment the data reaches - A TABLE IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): read before the key
    first_ = int(ds["matrix"]["starts"][0])
    settled = (MATRIX or W.matrix)(ds, g["set"], dq.FLOOR, size, first_, W.final_cut(ds, first_, size, parts, reach), parts)
    key = (sel.packed(g), size, parts, W.set_id(settled), id(MATRIX), reach)   # KEPT BY WHAT IT READS (2026-11-04): its names' candles the store can no longer write and who was in the set, never the world's version; nothing under way is built to ask
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    import derivations as _dv
    with _dv.one_build(("groups", key)):                                        # ONE BUILD PER KEY (derivations.one_build)
        hit = _TABLES.get(key)                                                # built by whoever held the lock before us
        if hit is not None:
            return hit
        mx = ds["matrix"]
        first = int(mx["starts"][0])
        M = (MATRIX or W.matrix)(ds, g["set"], dq.FLOOR, size, first, reach, parts)
        since, parent = None, None
        if g["g"] in ("super", "cluster"):                                   # A DERIVATION CARRIES THE INPUTS IT WAS MADE FROM, SLOT BY SLOT (2026-10-29): the table on disk, resumed from the first slot whose inputs changed
            path = _table_path(g, size, parts) if TABLE_DIR is not None and (MATRIX is None or _PERSIST_RIG) else None
            kept = _table_load(path, M.ids, M.starts) if path is not None else None
            read_k = W.settled_m(M)
            whole = kept is not None and kept["read_k"] is not None and kept["read_k"] <= M.m and kept["read"] == W.set_id(M, kept["read_k"])   # A TABLE WHOSE CANDLES AND MEMBERSHIP ARE THE SAME holds through there: nothing hashed, only the slots after it keyed
            candles = _candle_ids(g, M)
            keys = (kept["keys"][:kept["read_k"]] + _slot_keys(g, M, kept["read_k"])) if whole else _slot_keys(g, M, 0, kept, candles)
            if g["g"] == "super":
                group, since, cls_h, born_h, fresh_h = _super(g, M, kept, keys)
                arrays = {"group": group, "since": since, "cls": cls_h, "born": born_h, "fresh": fresh_h}
            else:
                group, parent = _cluster(g, M, kept, keys)
                arrays = {"group": group, "parent": _padded(parent)}
            if path is not None and not (whole and keys == kept["keys"] and candles == kept["candles"] and len(kept["group"][0]) == M.m and kept["read_k"] == read_k):
                _table_save(path, M.ids, M.starts, keys, candles, arrays, W.set_id(M, read_k), read_k)
        else:
            group = {"basket": lambda: _basket(g, M, size, parts), "sector": lambda: _sector(g, M)}[g["g"]]()
        if parent is None:                                                     # a grouping that nests nothing: every group under the root
            parent = [[-1] * (int(group[:, j].max()) + 1 if (group[:, j] >= 0).any() else 0) for j in range(M.m)]
        hit = {"ids": list(M.ids), "row": {t: i for i, t in enumerate(M.ids)}, "starts": np.asarray(M.starts, dtype=np.int64), "ends": np.asarray(M.ends, dtype=np.int64),
               "group": group, "parent": parent, "count": [len(p) for p in parent], "_held": {}, "since": since, "size": size, "key": key}
        return _TABLES.put(key, hit)


def members_at(G, name, j):
    """The names of `name`'s group at slot j (name included) - every name the innermost circle holding it holds (held_at) - or [] when it has none there."""
    i = G["row"].get(name)
    if i is None or G["group"][i, j] < 0:
        return []
    return [G["ids"][r] for r in held_at(G, j)[int(G["group"][i, j])]]


def _selftest():
    """Groups by hand on matrices built in memory: a cluster grouping with a hand tree (the names a node's own atoms hold share a label, the
    root's atoms and a non-member have none); a basket by a line (the ordering at the last candle of the line's size ended by the slot,
    cut every 2; a name without a value has none; a finer cut refused with the reason); a sector grouping; the tag round trip."""
    import facts as _f
    import comove as _cm_r
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    global MATRIX, TREE, SECTORS, TABLE_DIR, _MARKS_CALLS, _PERSIST_RIG
    import scratch
    import shutil as _sh
    table_dir_was = TABLE_DIR
    TABLE_DIR = None
    C = np.array([[10, 12, 14, 16, 18, 20], [30, 28, np.nan, 26, 24, 22], [11, 13, 16, 16, 30, 30], [5, 5, 5, 5, 5, 5], [1, 2, 3, 4, 5, 6]], dtype=float)
    member = np.ones((5, 6), dtype=bool); member[1, 4] = False
    S = 86_400 * 10 ** 9
    st_, en_ = np.arange(6, dtype=np.int64) * S, np.arange(6, dtype=np.int64) * S + S
    ids = ["A", "B", "C", "D", "E"]
    F = {"c": C, "v": np.where(np.isnan(C), np.nan, 2e6), "vw": C.copy()}

    import world as _W
    load_was = dq._load
    dq._load = lambda: {"matrix": {"starts": np.array([0], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    MATRIX = _W.hand(ids, st_, en_, F, member)                           # the world's own matrix over the hand candles (world.hand)
    _f.MATRIX = MATRIX
    try:
        _TABLES.clear(); _f._TABLES.clear()
        # the cluster grouping: a hand tree - before slot 3 {A, B} own node x, {C, D} node y, E among the root's atoms; from slot 3 {A, C, E} one node, B and D the root's
        TREE = lambda end_ns, ids_: _cm_r.hand_tree({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if end_ns < int(en_[3]) else {"A": "r.0", "C": "r.0", "E": "r.0"})
        g = {"g": "cluster", "set": "sp500", "window": 3, "res": "1D"}
        G = table(g, "1D")
        grp = G["group"]
        chk("A CLUSTER GROUPING AT EVERY SLOT: the names a node's own atoms hold share a label there, the root's atoms have none, and the groups change with the tree (slot 3 on: A, C and E together, B and D none)",
            grp[0, 0] == grp[1, 0] and grp[2, 0] == grp[3, 0] and grp[0, 0] != grp[2, 0] and grp[4, 0] == -1 and grp[0, 3] == grp[2, 3] == grp[4, 3] and grp[1, 3] == -1 and grp[3, 3] == -1
            and G["count"][0] == 2 and G["count"][3] == 1 and members_at(G, "A", 0) == ["A", "B"] and members_at(G, "E", 0) == [] and members_at(G, "A", 5) == ["A", "C", "E"], grp.tolist())
        chk("THE TAG ROUND TRIP: ~g<recipe> back to the grouping; a bad tag refused", of_tag(tag(g)) == g and tag(g).startswith("~g") and _refused(lambda: of_tag("~uxx")), tag(g))
        # THE GROUP A GROUPING GIVES A NAME IS THE INNERMOST CIRCLE HOLDING IT, WITH EVERY NAME THAT CIRCLE HOLDS (comove.circle_names): a hand tree
        # with a circle inside a circle - r.0 holds A directly and r.0.0 (C, D) inside it; B among r.1's own atoms; E the root's; at slot 4 B is
        # out of the set (the tree's moment, no cadence: the slot itself), so it is in no circle there
        TREE = lambda end_ns, ids_: _cm_r.hand_tree({"A": "r.0", "C": "r.0.0", "D": "r.0.0", "B": "r.1"})
        _TABLES.clear()
        GN = table(dict(g, window=2), g["res"])
        own_ok = members_at(GN, "A", 0) == ["A", "C", "D"] and members_at(GN, "C", 0) == ["C", "D"] and members_at(GN, "B", 0) == ["B"] and members_at(GN, "E", 0) == []
        held_ok = [sorted(GN["ids"][r_] for r_ in rows) for rows in held_at(GN, 0)] == [["A", "C", "D"], ["B"], ["C", "D"]] and GN["parent"][0] == [-1, -1, 0] and GN["count"][0] == 3
        chk("A CIRCLE HOLDS EVERY NAME UNDER IT: A's group (its innermost circle r.0) holds A and the circle inside it (C, D); C's group is that inner circle, C and D; B's its own; E the root's has none; B out of the set at the tree's moment is in no circle",
            own_ok and held_ok and members_at(GN, "B", 4) == [] and members_at(GN, "A", 4) == ["A", "C", "D"], (members_at(GN, "A", 0), members_at(GN, "C", 0), GN["parent"][0], members_at(GN, "B", 4)))
        TREE = lambda end_ns, ids_: _cm_r.hand_tree({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if end_ns < int(en_[3]) else {"A": "r.0", "C": "r.0", "E": "r.0"})
        _TABLES.clear()
        # the basket grouping: by the dollars at the slot (one volume, so the close's order), cut every 2 - slot 0: B 30, C 11, A 10, D 5, E 1 -> boxes {B, C}, {A, D}, {E}; B out of the set at slot 4
        gb = {"g": "basket", "set": "sp500", "line": "dollars", "res": "1D", "per": 2}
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
            and _refused(lambda: check({"g": "cluster", "set": "sp500", "window": 1, "res": "1D"})) and _refused(lambda: check({"g": "super", "set": "sp500", "res": "1D"})))
        # SUPERCLUSTERS (2026-10-28/29): six names over seven slots, E and F listed at slot 3; the trees by hand - slot 0 none (unmeasured); slots 1-2 A and B in
        # two sub-circles of ONE top-level circle, C and D one circle; slot 3 C and D part (D a circle of its own), E and F enter A's circle; slot 4 C and D
        # together again; slot 5 A and B both unplaced (loose at the root); slot 6 A and B back in one circle, F unplaced while E sits in a circle
        S7 = 7
        st7, en7 = np.arange(S7, dtype=np.int64) * S, np.arange(S7, dtype=np.int64) * S + S
        member6 = np.ones((6, S7), dtype=bool); member6[4, :3] = False; member6[5, :3] = False
        C6 = np.array([[10, 12, 14, 16, 18, 20, 22], [30, 28, 26, 26, 24, 22, 20], [11, 13, 16, 16, 30, 30, 30], [5, 5, 5, 5, 5, 5, 5],
                       [np.nan, np.nan, np.nan, 4, 5, 6, 7], [np.nan, np.nan, np.nan, 2, 2, 2, 2]], dtype=float)
        world6 = lambda: _W.hand(["A", "B", "C", "D", "E", "F"], st7, en7, {"c": C6.copy(), "v": np.where(np.isnan(C6), np.nan, 2e6), "vw": C6.copy()}, member6)   # the world as C6 stands (a changed close: a new world)

        mk6 = world6()
        MATRIX = mk6
        trees7 = {1: {"A": "r.0.1", "B": "r.0.2", "C": "r.1", "D": "r.1"}, 2: {"A": "r.0.1", "B": "r.0.2", "C": "r.1", "D": "r.1"},
                  3: {"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.2", "E": "r.0", "F": "r.0"}, 4: {"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1", "E": "r.0", "F": "r.0"},
                  5: {"C": "r.1", "D": "r.1", "E": "r.0", "F": "r.0"}, 6: {"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1", "E": "r.0"}}
        TREE = lambda end_ns, ids_: _cm_r.hand_tree(trees7.get(int(end_ns // S) - 1, {}))
        gs = {"g": "super", "set": "sp500", "window": 2, "res": "1D"}
        G6 = table(gs, "1D")
        u, w = G6["group"], G6["since"]
        chk("SUPERCLUSTERS AT EVERY SLOT: slot 0 unmeasured (no group); slots 1-2 A and B one set (two sub-circles of ONE top-level circle), C and D another, E and F absent; slot 3 C and D parted for good (together again at slot 4, still apart), E and F a set of their own (in A's circle, never A's set); slot 5 A and B both unplaced - no group shown, the set survives; slot 6 A and B one set again, F unplaced while E sits in a circle - E F parted",
            (u[:, 0] == -1).all() and u[0, 1] == u[1, 1] >= 0 and u[2, 1] == u[3, 1] >= 0 and u[0, 1] != u[2, 1] and u[4, 1] == -1 and u[5, 1] == -1
            and u[0, 3] == u[1, 3] >= 0 and u[2, 3] == -1 and u[3, 3] == -1 and u[4, 3] == u[5, 3] >= 0 and u[4, 3] != u[0, 3]
            and u[2, 4] == -1 and u[3, 4] == -1 and u[0, 4] == u[1, 4] >= 0 and u[4, 4] == u[5, 4] >= 0
            and u[0, 5] == -1 and u[1, 5] == -1 and u[4, 5] == u[5, 5] >= 0
            and u[0, 6] == u[1, 6] >= 0 and u[4, 6] == -1 and u[5, 6] == -1 and u[2, 6] == -1
            and G6["count"][0] == 0 and G6["count"][1] == 2 and G6["count"][3] == 2 and G6["count"][5] == 1 and G6["count"][6] == 1
            and members_at(G6, "A", 3) == ["A", "B"] and members_at(G6, "E", 4) == ["E", "F"] and members_at(G6, "C", 4) == [] and members_at(G6, "A", 6) == ["A", "B"] and members_at(G6, "E", 6) == [], u.tolist())
        chk("SINCE: the slot a set became itself - A B since slot 1, still at slot 4 and at slot 6 (the unplaced slot 5 did not end it); E F since slot 3 (listed at 3, never A's set); none where there is no group",
            w[0, 1] == 1 and w[0, 4] == 1 and w[1, 4] == 1 and w[0, 6] == 1 and w[1, 6] == 1 and w[4, 3] == 3 and w[5, 5] == 3 and w[2, 3] == -1 and w[0, 0] == -1 and w[0, 5] == -1, w.tolist())
        s3 = sets_at(gs, int(st7[3]) + 1)
        chk("THE SETS AT A SLOT for the treemap: largest first (ties by leader), the leader first inside (the largest dollar volume: B over A, E over F), since the start of the slot the set became itself; one set at slot 6; none at an unmeasured slot",
            [x["members"] for x in s3] == [["B", "A"], ["E", "F"]] and s3[0]["since"] == int(st7[1]) // 1_000_000 and s3[1]["since"] == int(st7[3]) // 1_000_000
            and [x["members"] for x in sets_at(gs, int(st7[6]) + 1)] == [["A", "B"]] and sets_at(gs, int(st7[0]) + 1) == [] and sets_at(gs, int(st7[0])) == [], s3)   # slot 6's window (slots 5-6): A 20 + 22, B 22 + 20 - a tie, the leader by name
        chk("THE SUPER TAG ROUND TRIP", of_tag(tag(gs)) == gs, tag(gs))
        # THE CLUSTERING IN FORCE AT A MOMENT: ITS CADENCE (2026-10-30): four names over the first twelve trading days of 2024 (the cut's own slots),
        # a hand tree per slot end - slots 0-4 {A B} {C D}, 5-9 {A C} {B D}, 10-11 {A B C}; with a cadence of a week each slot reads the tree of the
        # last slot ended by the end of the last week slot ended by it - a week's slot closes with its last trading day's slot (Jan 6 00:00 for the
        # week of Jan 2-5): Jan 2-4 no clustering in force yet, from Jan 5's close through Jan 11 Jan 5's tree (slot 3: {A B} {C D}), from Jan 12's
        # close Jan 12's (slot 8: {A C} {B D}); the trees asked are those two alone
        import datetime as _dt
        calX = XT.Calendar.xnys()
        tX = int(_dt.datetime(2024, 1, 2, tzinfo=_dt.timezone.utc).timestamp()) * 1_000_000_000
        slX = XT.slots(calX, tX, tX + 24 * 86400 * 1_000_000_000, "1D", _c.SESSION)[:12]
        stX, enX = np.array([x[0] for x in slX], dtype=np.int64), np.array([x[1] for x in slX], dtype=np.int64)
        CX = np.array([[10 + j for j in range(12)], [30 - j for j in range(12)], [11 + 2 * j for j in range(12)], [5.0] * 12], dtype=float)
        FX = {"c": CX, "v": np.full(CX.shape, 2e6), "vw": CX.copy()}

        mkX = _W.hand(["A", "B", "C", "D"], stX, enX, FX, np.ones((4, 12), dtype=bool))
        MX = mkX(None, "sp500", None, "1D", int(stX[0]), int(enX[-1]), _c.SESSION)   # the whole hand stretch, as a matrix
        MATRIX = mkX
        treesX = lambda j: ({"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1"} if j < 5 else {"A": "r.0", "C": "r.0", "B": "r.1", "D": "r.1"} if j < 10 else {"A": "r.0", "B": "r.0", "C": "r.0"})
        askedX = []
        TREE = lambda end_ns, ids_: (askedX.append(int(np.searchsorted(enX, int(end_ns), side="right")) - 1), _cm_r.hand_tree(treesX(int(np.searchsorted(enX, int(end_ns), side="right")) - 1)))[1]
        gX = {"g": "cluster", "set": "sp500", "window": 2, "res": "1D", "cadence": "1W"}
        _TABLES.clear()
        GX = table(gX, "1D")
        x_ = GX["group"]
        same = lambda j, a_, b_: x_[a_, j] >= 0 and x_[a_, j] == x_[b_, j]
        chk("THE CLUSTERING IN FORCE AT A MOMENT: a cadence of a week over the cut's trading days - Jan 2-4 no clustering in force (no week has closed over the data), from the week's close (Jan 5's slot end) through Jan 11 Jan 5's tree ({A B} {C D}), from Jan 12's close Jan 12's ({A C} {B D}); only those two trees were asked; the slots of one week share their input key",
            len(slX) == 12 and (x_[:, :3] == -1).all() and all(same(j, 0, 1) and same(j, 2, 3) and not same(j, 0, 2) for j in range(3, 8))
            and all(same(j, 0, 2) and same(j, 1, 3) and not same(j, 0, 1) for j in range(8, 12)) and set(askedX) == {3, 8}
            and len(set(_slot_keys(gX, MX)[3:8])) == 1 and len(set(_slot_keys(gX, MX)[8:12])) == 1 and _slot_keys(gX, MX)[3] != _slot_keys(gX, MX)[8],
            (x_.tolist(), sorted(set(askedX)), [XT.wall(int(e)) for e in enX]))
        chk("THE CADENCE RIDES THE TAG, AND IS CHECKED: the tag round-trips with it; a cadence that is no size is refused", of_tag(tag(gX)) == gX and _refused(lambda: check({**gX, "cadence": "1X"})), tag(gX))
        # ONE HAND TREE, TWO READERS (the owner, comove.circle_names, read by groups and by the lineage table): the same twelve days, six names,
        # a week's cadence - births at Jan 5's close (slot 3) and Jan 12's (slot 8). Each tree: r.0 holds A and B directly and the circle r.0.0
        # (C, D) inside it; E alone in r.1; F clustered at both. B leaves the set at slot 5, F joins it at slot 5. A circle keeps its names until
        # it re-forms: B stays in A's group through slot 7 and is in none from slot 8; F waits for the re-forming at slot 8.
        import lineage as _ln_r
        idsY = ["A", "B", "C", "D", "E", "F"]
        CY = np.array([[10 + j for j in range(12)], [30 - j for j in range(12)], [11 + 2 * j for j in range(12)], [5.0 + j for j in range(12)], [20.0] * 12, [3.0 + j for j in range(12)]], dtype=float)
        memY = np.ones((6, 12), dtype=bool); memY[1, 5:] = False; memY[5, :5] = False
        tree_was = TREE
        MATRIX = _W.hand(idsY, stX, enX, {"c": CY, "v": np.full(CY.shape, 2e6), "vw": CY.copy()}, memY)
        treeY = _cm_r.hand_tree({"A": "r.0", "B": "r.0", "C": "r.0.0", "D": "r.0.0", "E": "r.1", "F": "r.0"})
        bY = [int(enX[3]), int(enX[8])]
        insideY = {b_: {t for i_, t in enumerate(idsY) if memY[i_, int(np.searchsorted(enX, b_))]} for b_ in bY}
        TREE = lambda end_ns, ids_: treeY
        gY = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}

        def readY():
            """groups' answer and circle_names' at every slot: (names of each name's group by groups, by the owner)."""
            _TABLES.clear()
            GY = table(gY, gY["res"])
            by_g, by_o = {}, {}
            for j in range(12):
                jb = -1 if j < 3 else 3 if j < 8 else 8                          # the births by hand: Jan 5 and Jan 12
                if jb < 0:
                    continue
                names_o = _cm_r.circle_names(treeY, insideY[int(enX[jb])])
                inner = {t: nid for nid, (own, _w) in names_o.items() if nid != "r" for t in own}
                for t in idsY:
                    by_g[(t, j)] = members_at(GY, t, j)
                    by_o[(t, j)] = sorted(names_o[inner[t]][1]) if t in inner else []
            return by_g, by_o
        handY = {}
        for j in range(3, 12):
            for t in idsY:
                if j < 8:
                    handY[(t, j)] = {"A": ["A", "B", "C", "D"], "B": ["A", "B", "C", "D"], "C": ["C", "D"], "D": ["C", "D"], "E": ["E"], "F": []}[t]
                else:
                    handY[(t, j)] = {"A": ["A", "C", "D", "F"], "B": [], "C": ["C", "D"], "D": ["C", "D"], "E": ["E"], "F": ["A", "C", "D", "F"]}[t]
        gY_, oY_ = readY()
        agree = all(gY_[k] == oY_[k] for k in oY_) and len(oY_) == 54
        hand_ok = all(gY_[k] == handY[k] for k in handY)
        _ln_r.TREES, _ln_r.BIRTHS, _ln_r.TABLE_DIR = (lambda b_: dict(treeY, inside=sorted(insideY[int(b_)]))), bY, None
        _ln_r._TABLES.clear()
        try:
            TL = _ln_r.table(gY)
            lin_ok = all(sorted(rec["members"]) == sorted(_cm_r.circle_names(treeY, insideY[bY[k]])[rec["node"]][1]) for k, per in enumerate(TL["periods"]) for rec in per.values())
            node_r0 = [[sorted(rec["members"]) for rec in per.values() if rec["node"] == "r.0"] for per in TL["periods"]]
            lin_ok = lin_ok and node_r0 == [[["A", "B", "C", "D"]], [["A", "C", "D", "F"]]] and node_r0[0][0] == gY_[("A", 5)] and node_r0[1][0] == gY_[("A", 9)]
        finally:
            _ln_r.TREES, _ln_r.BIRTHS = None, None
            _ln_r._TABLES.clear()
        chk("ONE HAND TREE, TWO READERS: groups' names of each name's group equal circle_names' at every slot (%d), and the hand answer; the lineage table's periods from the same tree hold the same names (A's circle A B C D, then A C D F)" % len(oY_), agree and hand_ok and lin_ok, (agree, hand_ok, lin_ok))
        chk("A NAME LEAVING THE SET BETWEEN BIRTHS STAYS IN ITS CIRCLE UNTIL THE RE-FORMING, A JOINER WAITS FOR IT: B, out of the set from slot 5, in A's group through slot 7 and in none from slot 8; F, in the set from slot 5, in none until slot 8",
            all(gY_[("B", j)] == ["A", "B", "C", "D"] for j in range(5, 8)) and gY_[("B", 8)] == [] and all(gY_[("F", j)] == [] for j in range(5, 8)) and gY_[("F", 8)] == ["A", "C", "D", "F"], {j: (gY_[("B", j)], gY_[("F", j)]) for j in (5, 7, 8)})
        names_real, circles_real = _cm_r.circle_names, _circles
        try:
            _cm_r.circle_names = lambda tree, inside: {nid: (own, own) for nid, (own, _w) in names_real(tree, inside).items()}   # BROKEN ON PURPOSE: the owner says a circle holds its own names alone
            try:
                gB, oB = readY()
                red_owner = not all(gB[k] == handY[k] for k in handY)
            except RuntimeError as e_owner:
                red_owner = "circle_names" in str(e_owner)
            _cm_r.circle_names = names_real
            globals()["_circles"] = lambda tree, inside, order: (circles_real(tree, inside, order)[0], [-1] * len(circles_real(tree, inside, order)[1]))   # BROKEN ON PURPOSE: groups forgets which circle is inside which
            gB2, oB2 = readY()
            red_groups = not all(gB2[k] == oB2[k] for k in oB2)
        finally:
            _cm_r.circle_names = names_real
            globals()["_circles"] = circles_real
            _TABLES.clear()
            MATRIX, TREE = mkX, tree_was
        chk("...EACH BREAK RED: the owner saying a circle holds its own names alone, and groups forgetting which circle is inside which", red_owner and red_groups, (red_owner, red_groups))
        fine, coarse = "1h", "1M"                                               # a size inside the clustering's candles, and one of whole months
        gL, g0 = dict(gX, cadence=gX["res"]), {k_: v_ for k_, v_ in gX.items() if k_ != "cadence"}
        askedX.clear(); _TABLES.clear()
        xL = table(gL, gX["res"])["group"]
        askL = sorted(set(askedX)); askedX.clear(); _TABLES.clear()
        x0 = table(g0, gX["res"])["group"]
        chk("THE CADENCE IS A SIZE, ALWAYS SET: re-formed every candle of the clustering's own size is the clustering at every slot - the same trees asked, the same groups, the same keys as the tree at each slot; a cadence finer than the clustering's candles (an hour over days) is refused by name, a month is not",
            np.array_equal(xL, x0) and askL == sorted(set(askedX)) and _slot_keys(gL, MX) == _slot_keys(g0, MX) and all(_born_slot(gL, MX, j) == j for j in range(12))
            and _refused(lambda: check(dict(gX, cadence=fine))) and not _refused(lambda: check(dict(gX, cadence=coarse))), (xL.tolist(), x0.tolist()))
        # THE LIFELONG WINDOW (2026-10-30): the same twelve days, the window every candle known at the slot - the tree asked at every slot, each slot's key its own (the window grows), the key naming all
        gA = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D"}
        askedX.clear(); _TABLES.clear()
        GA = table(gA, "1D")
        a_ = GA["group"]
        sameA = lambda j, p_, q_: a_[p_, j] >= 0 and a_[p_, j] == a_[q_, j]
        kA = _slot_keys(gA, MX)
        chk("THE LIFELONG WINDOW AS A GROUPING: every slot reads the tree over every candle to it - slots 0-4 {A B} {C D}, 5-9 {A C} {B D}, 10-11 {A B C} with D alone; twelve trees asked, twelve distinct keys each naming the window all; the tag round-trips; a window that is neither a count nor all is refused",
            all(sameA(j, 0, 1) and sameA(j, 2, 3) and not sameA(j, 0, 2) for j in range(0, 5)) and all(sameA(j, 0, 2) and sameA(j, 1, 3) and not sameA(j, 0, 1) for j in range(5, 10))
            and all(sameA(j, 0, 1) and sameA(j, 0, 2) and a_[3, j] == -1 for j in range(10, 12)) and sorted(set(askedX)) == list(range(12)) and len(set(kA)) == 12 and all("|all|" in k for k in kA)
            and of_tag(tag(gA)) == gA and _refused(lambda: check({**gA, "window": "some"})), (a_.tolist(), sorted(set(askedX)), kA[0]))
        MATRIX = mk6
        TREE = lambda end_ns, ids_: _cm_r.hand_tree(trees7.get(int(end_ns // S) - 1, {}))
        _TABLES.clear()
        # A DERIVATION CARRIES THE INPUTS IT WAS MADE FROM, SLOT BY SLOT (2026-10-29): the table kept on disk, resumed from the first slot whose inputs changed
        TABLE_DIR = Path(scratch.folder(prefix="orchard-groups-")); _PERSIST_RIG = True
        try:
            _TABLES.clear(); _MARKS_CALLS = 0
            G7 = table(gs, "1D")
            built = _MARKS_CALLS
            _TABLES.clear(); _MARKS_CALLS = 0
            G7b = table(gs, "1D")
            chk("THE TABLE KEPT ON DISK: the same world asked again after the process forgot computes no slot's marks and reads the same table",
                built == S7 and _MARKS_CALLS == 0 and np.array_equal(G7b["group"], G7["group"]) and np.array_equal(G7b["since"], G7["since"]) and G7b["count"] == G7["count"], (built, _MARKS_CALLS))
            sk_was = globals()["_slot_key"]
            hashed_keys = []
            globals()["_slot_key"] = lambda g_, M_, j_: (hashed_keys.append(j_), sk_was(g_, M_, j_))[1]
            try:
                _TABLES.clear(); _MARKS_CALLS = 0
                G7e = table(gs, "1D")
                held_keys = list(hashed_keys)
                world_again = world6()
                MATRIX = world_again
                _TABLES.clear(); _MARKS_CALLS = 0
                G7f = table(gs, "1D")
                new_world_keys = list(hashed_keys)
            finally:
                globals()["_slot_key"] = sk_was
                MATRIX = world6()
            chk("...KEPT BY WHAT IT READ: asked again and in a new world over the same candles and membership, no slot's key is hashed and no marks computed; the table is the same",
                held_keys == [] and new_world_keys == [] and _MARKS_CALLS == 0 and np.array_equal(G7e["group"], G7["group"]) and np.array_equal(G7f["group"], G7["group"]) and G7e["key"][3] == G7f["key"][3], (held_keys, new_world_keys, _MARKS_CALLS))
            C6[0, 5] = 99.0                                                                    # the world changes at slot 5: A's close there, and the tree there places A and B
            trees7[5] = {"A": "r.0", "B": "r.0", "C": "r.1", "D": "r.1", "E": "r.0", "F": "r.0"}
            MATRIX = world6()
            _TABLES.clear(); _MARKS_CALLS = 0
            G7c = table(gs, "1D")
            resumed = _MARKS_CALLS
            _sh.rmtree(TABLE_DIR, ignore_errors=True); TABLE_DIR.mkdir()
            _TABLES.clear(); _MARKS_CALLS = 0
            G7d = table(gs, "1D")
            chk("RESUMED FROM THE FIRST CHANGED SLOT: a close changed at slot 5 - the slots from 5 on are computed again (2 of 7), the ones before are the kept table's, and the result is the table built from nothing (A and B one set through slot 5 now, since slot 1)",
                resumed == 2 and _MARKS_CALLS == S7 and np.array_equal(G7c["group"], G7d["group"]) and np.array_equal(G7c["since"], G7d["since"]) and G7c["group"][0, 5] == G7c["group"][1, 5] >= 0 and G7c["since"][0, 5] == 1,
                (resumed, _MARKS_CALLS, G7c["group"].tolist(), G7d["group"].tolist()))
            was_close, C6[1, 1] = C6[1, 1], 77.0                                               # another close moves: its slot and the window's two after it read it, the rest do not
            MATRIX = world6()
            hashed_keys = []
            globals()["_slot_key"] = lambda g_, M_, j_: (hashed_keys.append(j_), sk_was(g_, M_, j_))[1]
            try:
                _TABLES.clear(); _MARKS_CALLS = 0
                G7m = table(gs, "1D")
            finally:
                globals()["_slot_key"] = sk_was
            moved_keys = list(hashed_keys)
            _sh.rmtree(TABLE_DIR, ignore_errors=True); TABLE_DIR.mkdir()
            _TABLES.clear()
            G7n = table(gs, "1D")
            chk("...A MOVED CELL RE-HASHES ONLY THE SLOTS WHOSE WINDOW HOLDS IT: a close at slot 1 under a window of 2 hashes slots 1, 2 and 3 of the 7, and the table is the one made from nothing",
                moved_keys == [1, 2, 3] and np.array_equal(G7m["group"], G7n["group"]) and np.array_equal(G7m["since"], G7n["since"]), (moved_keys, G7m["group"].tolist(), G7n["group"].tolist()))
            C6[1, 1] = was_close
            MATRIX = world6()
            _sh.rmtree(TABLE_DIR, ignore_errors=True); TABLE_DIR.mkdir()
            _TABLES.clear()
            table(gs, "1D")
            js_ = _table_path(gs, "1D", _c.SESSION).with_suffix(".json")
            meta_ = fileio.read_json(js_)
            chk("...the candles are kept beside the keys, one per slot, in order", len(meta_["candles"]) == S7, meta_.get("candles"))
            fileio.write_json(js_, {k_: v_ for k_, v_ in meta_.items() if k_ != "candles"})
            hashed_keys = []
            globals()["_slot_key"] = lambda g_, M_, j_: (hashed_keys.append(j_), sk_was(g_, M_, j_))[1]
            try:
                _TABLES.clear(); _MARKS_CALLS = 0
                table(gs, "1D")
            finally:
                globals()["_slot_key"] = sk_was
            chk("...a table kept before they were, its read standing, hashes nothing and takes them on at this read", hashed_keys == [] and _MARKS_CALLS == 0 and fileio.read_json(js_).get("candles") == meta_["candles"], (hashed_keys, _MARKS_CALLS))
            gc = {"g": "cluster", "set": "sp500", "window": 2, "res": "1D"}
            _TABLES.clear(); _MARKS_CALLS = 0
            Gc1 = table(gc, "1D"); b1 = _MARKS_CALLS
            C6[2, 3] = 77.0                                                                    # C's close at slot 3: the windows ending at 3 and 4 change
            MATRIX = world6()
            _TABLES.clear(); _MARKS_CALLS = 0
            Gc2 = table(gc, "1D")
            chk("THE CLUSTER GROUPING'S TABLE, KEPT TOO: a changed close recomputes the slots whose window holds it alone - the window of two candles and the one before it: 3 of 7", b1 == S7 and _MARKS_CALLS == 3 and Gc2["group"].shape == Gc1["group"].shape, (b1, _MARKS_CALLS))
        finally:
            _sh.rmtree(TABLE_DIR, ignore_errors=True)
            TABLE_DIR = None; _PERSIST_RIG = False
    finally:
        MATRIX = None; TREE = None; SECTORS = None; _f.MATRIX = None
        dq._load = load_was
        _TABLES.clear(); _f._TABLES.clear()
        TABLE_DIR = table_dir_was
    # THE WALK'S NUMBER IS THE WALK'S (2026-11-04: it read 1.3 % for the whole of a superclusters' ask): a pass below it ticks at each slot, as a tree being built does
    import derivations as _dv_c
    marks_real, seen_c = _tree_at, {}
    M_c = _W.hand(ids, st_, en_, F, member)({"matrix": {"starts": st_}, "mtime": 0, "by_t": {}}, "sp500", 0, "1D", int(st_[0]), int(en_[-1]), _c.SESSION)
    for name_c, walk_c in (("super", _super), ("cluster", _cluster)):
        said_c = []

        def marks_c(g_, M_, j_):
            said_c.append(_dv_c._PROGRESS.get("rig count"))
            _dv_c.tick(7, 521)
            return None
        globals()["_tree_at"] = marks_c
        _dv_c.bind("rig count")
        try:
            walk_c({"g": name_c, "set": "sp500", "window": 3, "res": "1D"}, M_c)
        finally:
            _dv_c._progdone("rig count")
            globals()["_tree_at"] = marks_real
        seen_c[name_c] = said_c
    m_c = M_c.m
    was_code = _table_code()
    p_a = _table_path(g, "x", ("p",))
    _CODE["code"] = "another code"
    p_b = _table_path(g, "x", ("p",))
    _CODE["code"] = was_code
    chk("A GROUP TABLE IS KEPT BY THE CODE THAT MADE IT: another code another file, side by side", p_a != p_b and _table_path(g, "x", ("p",)) == p_a and len(was_code) == 32)
    chk("A GROUP'S TABLE COUNTS ITS OWN WALK: the number moves with the slots, a tick below it stops on a cancel and leaves the number alone",
        all([x[:2] for x in seen_c[k]] == [(j_, m_c) for j_ in range(m_c)] for k in seen_c), seen_c)
    # THE FLOOR IS ONE RULE AT EVERY CUT: a 1-day clustering from the data's first day (2018-01-02), each window (60 candles, and the lifelong),
    # read at its own cut, a finer one (4 hours) and a coarser one (1 week) over 90 sessions. The first slot with a tree is the first whose end
    # has the floor's candles behind it - the 41st session's close (40 returns), found here from the calendar's own 1-day slots; before it no
    # tree and no structure asked (the world refuses a moment before the first close, as dataset_query._view does), from it the structure of
    # every slot; the slot's key (_slot_keys) says 'none' exactly where no tree is known. At the coarser cut a slot index is not a count of
    # the clustering's candles: the lifelong window there reads the days behind the week, not the weeks
    import types
    import comove as _cm_f
    cal_f = XT.Calendar.xnys()
    d_f = [d for d in cal_f.dates if d >= "2018-01-02"][:90]
    span_f = XT.stretches(cal_f, [(d_f[0], d_f[-1])])[0]
    DAY_f = XT.size_named(1, "day")
    days_f = XT.slots(cal_f, *span_f, DAY_f, _c.SESSION)
    close0, need_f = int(days_f[0][1]), int(days_f[_cm_f.CMV_MIN_OVERLAP][1])     # the first session's close; the close with the floor's candles behind it
    was_f = (_cm_f.Struct, _cm_f.world_tree, _cm_f.cached_tree, TREE, globals()["_slot_key"])
    rule_f = {}
    try:
        globals()["TREE"] = None
        _cm_f.world_tree, _cm_f.cached_tree = (lambda S_: "a tree"), (lambda k_: None)
        globals()["_slot_key"] = lambda g_, M_, j_: "key"
        for cut_f in (DAY_f, XT.size_named(4, "hour"), XT.size_named(1, "week")):
            sl_f = XT.slots(cal_f, *span_f, cut_f, _c.SESSION)
            M_f = types.SimpleNamespace(ids=["A"], starts=np.asarray([s_ for s_, _e in sl_f], dtype=np.int64), ends=np.asarray([e_ for _s, e_ in sl_f], dtype=np.int64),
                                        size=cut_f, parts=_c.SESSION, member=np.ones((1, len(sl_f)), dtype=bool), m=len(sl_f))
            first_want = int(np.searchsorted(M_f.ends, need_f, side="left"))
            for win_f in (60, "all"):
                g_f = {"g": "cluster", "set": "sp500", "window": win_f, "res": DAY_f}
                asked = []

                def struct_f(set_, floor_, res_, win_, b_):
                    asked.append(int(b_))
                    if b_ < close0:
                        raise ValueError("no session closed by %s: the world holds nothing as of then" % XT.wall(b_))
                    return types.SimpleNamespace()
                _cm_f.Struct = struct_f
                trees = []
                for j_ in range(len(sl_f)):
                    try:
                        trees.append(_tree_at(g_f, M_f, j_))
                    except ValueError as ex_f:
                        trees.append("refused: %s" % ex_f)
                keys_f = [k_.rsplit("|m", 1)[0] for k_ in _slot_keys(g_f, M_f)]
                rule_f[(cut_f, win_f)] = (all(t_ is None for t_ in trees[:first_want]) and all(t_ == "a tree" for t_ in trees[first_want:])
                                          and asked == [int(e_) for e_ in M_f.ends[first_want:]] and 0 < first_want < len(sl_f)
                                          and all(k_ == "none" for k_ in keys_f[:first_want]) and all(k_ != "none" for k_ in keys_f[first_want:]),
                                          first_want, next((i_ for i_, t_ in enumerate(trees) if t_ is not None), None), len(asked))
    finally:
        _cm_f.Struct, _cm_f.world_tree, _cm_f.cached_tree, tg, sk_f = was_f
        globals()["TREE"], globals()["_slot_key"] = tg, sk_f
    chk("THE FLOOR IS ONE RULE AT EVERY CUT: at the clustering's own cut, a finer and a coarser one, for a window of 60 and the lifelong, the first slot with a tree is the first whose end has the floor's candles behind it; before it no tree, no structure asked and the key 'none'; from it the structure of every slot",
        len(rule_f) == 6 and all(v_[0] for v_ in rule_f.values()), {k_: v_[1:] for k_, v_ in rule_f.items() if not v_[0]})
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
