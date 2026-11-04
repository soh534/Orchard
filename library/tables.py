# -*- coding: utf-8 -*-
"""A LINE'S TABLE, ONE ON THE MACHINE (2026-11-04, the machine's map: one line over S&P 500 + macro took 15-19 s of CPU the first time in each process, 0.03 s
after, nothing kept it on disk, and every world rebuild threw it away in every process while no candle had moved; two children once stepped the same line side by side, 41 s and 42 s).

What the fact is: a line's value for a name at a candle is a function of that name's candles up to it and the machine's code, known once the candle has ended. No
other company, no set and no version of the world is part of it - sma:50 over two sets, 687 names in both, equal cell for cell. So there is one table per line x candle size
x parts of the day over every name asked so far, in a mapped file every process reads; a set is a view of its rows.

  <root>/<hash of the line, the size, the parts and the machine's code>/
    table.json         the pointer, replaced atomically and last: {file, shape, slots through `held`, names: {name: [row, k, r, its identity at k, its identity at r]}, free, machines}
    vals~<lay>.bin     float64, room for names x room for slots; a row's cells before its r are final and are never rewritten
    vals~<lay>.slots   int64, room for slots x 2 (each slot's start and end)
    machines~<n>.pkl   {name: [its machine after slot k, its machine after slot r]}

A ROW IS CURRENT WHEN ITS IDENTITY IS WHAT THE WORLD HOLDS (world.read_ids, read from the cube's digests: 0.1 ms over 672 names), derived on every read and never stamped. A name
whose candles through its r are the same reads its row whole, nothing stepped. Asked with more candles (a session landed), it steps on from its machine at k. A candle after k moved
(the newest trading days are asked again and can change): it steps from its machine at k into a new row, the old cells copied. A candle before k moved (a split, a logged fix): it
steps from its first candle into a new row. So no reader ever sees a half-written row: cells past a row's r are unread, a rewritten row is a new row, and the json that names it is
replaced last. A NEW LAY IS A NEW FILE (MAPPED FILE = NEW VERSION): a slot grid that moved or rows and slots run out; a reader on the old map keeps reading it, and its sweep
is refused until that reader lets go.

One writer per table across processes (a file lock a waiting ask can be cancelled out of), which finds the work already done when it gets the lock. Rows are made in pieces,
so an ask cancelled half way leaves its finished rows for the next one.

  read(key, M, step, keep, root) -> a Read, or None when M stops before the table does (a reader behind the table: its own to step)
    Read.vals                      M's names x M's slots, reading through to the map (Rows); Read.after() each name's machine after M's last slot
  step(M, start, begin, stop)      the maker's: (values name x slot, each name's machine after `stop`), each name from its machine `start[i]` (None: fresh) at the slot begin[i]

Run: python tables.py (the rig)."""
import hashlib
import itertools
import os
import pickle
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import fileio
import paths
import world as W
from memo import Memo

ROOT = paths.KEPT / "tables"
PIECE = 64                                               # names made between one save and the next
DISK_BYTES = 64 * 1024 ** 3                              # what the tables may take on disk: beyond it the least recently read go
_HELD = Memo(64)                                         # folder -> the table as this process last read it (memo.py: the request threads share it)
_MARKED = set()                                          # folders whose read marker this process has touched
_SAVES = itertools.count(1)                              # this process's saves: each save's machines a file of their own


class Rows(np.lib.mixins.NDArrayOperatorsMixin):
    """A SET'S VIEW OF A TABLE: names x slots, read through to the map - a row is no copy, a column reads its own cells; used whole (a mask, an arithmetic) it is an array. The candles after
    the final ones, this process's own for a reply, ride beside it (with_tail): a reply never copies the history."""
    __slots__ = ("_map", "_rows", "_m", "_tail", "shape", "dtype")
    ndim = 2

    def __init__(self, table_map, rows, m, tail=None, dtype=np.float64):
        self._map, self._rows, self._m, self._tail = table_map, np.asarray(rows, dtype=np.int64), int(m), tail
        self.shape = (len(self._rows), self._m + (0 if tail is None else tail.shape[1]))
        self.dtype = np.dtype(dtype)

    def with_tail(self, tail):
        """The same rows with these candles after them: names x their slots, this process's own."""
        return Rows(self._map, self._rows, self._m, tail, self.dtype)

    def any(self, axis=None):
        return np.asarray(self).any(axis=axis)

    @property
    def nbytes(self):
        """What it holds of its own beside the map."""
        return 0 if self._tail is None else int(self._tail.nbytes)

    def __len__(self):
        return self.shape[0]

    def __getitem__(self, at):
        i, j = at if isinstance(at, tuple) else (at, slice(None))
        w, m = self.shape[1], self._m
        r = self._rows[i]
        if isinstance(j, (int, np.integer)):
            if not -w <= j < w:
                raise IndexError("slot %d of %d" % (j, w))
            j = int(j) % w
            return np.asarray(self._map[r, j], dtype=self.dtype) if j < m else self._tail[i, j - m]
        if isinstance(j, slice):
            a, b, st = j.indices(w)
            if st == 1 and b <= m:
                return np.asarray(self._map[r, a:b], dtype=self.dtype)
            js = np.arange(a, b, st)
            on = js < m
            if np.ndim(r) == 0:
                out = np.empty(len(js), dtype=self.dtype)
                out[on] = self._map[r, js[on]]
                out[~on] = self._tail[i, js[~on] - m]
                return out
            out = np.empty((len(r), len(js)), dtype=self.dtype)
            out[:, on] = self._map[r[:, None], js[on][None, :]]
            out[:, ~on] = self._tail[i][:, js[~on] - m]
            return out
        js = np.asarray(j, dtype=np.int64)
        js = np.where(js < 0, js + w, js)
        on = js < m
        if np.ndim(r) == 0:                                  # one row at its own slots
            out = np.empty(js.shape, dtype=self.dtype)
            out[on] = self._map[r, js[on]]
            if not on.all():
                out[~on] = self._tail[i, js[~on] - m]
            return out
        out = np.empty(np.broadcast(r, js).shape, dtype=self.dtype)   # rows and slots in pairs
        r_, js_, on_ = np.broadcast_to(r, out.shape), np.broadcast_to(js, out.shape), np.broadcast_to(on, out.shape)
        out[on_] = self._map[r_[on_], js_[on_]]
        if not on_.all():
            names = np.broadcast_to(np.arange(self.shape[0])[i], out.shape)
            out[~on_] = self._tail[names[~on_], js_[~on_] - m]
        return out

    def __array__(self, dtype=None, copy=None):
        out = np.array(self._map[self._rows, :self._m], dtype=self.dtype)
        if self._tail is not None:
            out = np.hstack([out, self._tail])
        return out if dtype is None else out.astype(dtype)

    def __array_ufunc__(self, ufunc, method, *inputs, **kw):
        return getattr(ufunc, method)(*[np.asarray(x) if isinstance(x, Rows) else x for x in inputs], **kw)


class _Table:
    """A table as table.json named it when this process read it. Its map and machines stay readable whatever a later json names."""
    __slots__ = ("folder", "stamp", "file", "shape", "held", "names", "free", "machines", "vals", "slots", "_machines")

    def __init__(self, folder, stamp, d):
        self.folder, self.stamp = folder, stamp
        self.file, self.shape, self.held, self.free, self.machines = d["file"], tuple(d["shape"]), int(d["held"]), int(d["free"]), d["machines"]
        self.names = {t: (int(s[0]), int(s[1]), int(s[2]), bytes.fromhex(s[3]), bytes.fromhex(s[4])) for t, s in d["names"].items()}
        self.vals = np.memmap(folder / self.file, dtype=np.float64, mode="r", shape=self.shape)
        self.slots = np.memmap((folder / self.file).with_suffix(".slots"), dtype=np.int64, mode="r", shape=(self.shape[1], 2))
        self._machines = None

    def machine_map(self):
        if self._machines is None:
            self._machines = pickle.loads(fileio.read_bytes(self.folder / self.machines)) if self.machines else {}
        return self._machines


def _folder(key, root):
    return Path(root) / hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:16]


def _attach(folder):
    """The table as table.json names it now, or None: one stat when this process holds it already. A file swept between the json's read and its map: the newer json."""
    p = folder / "table.json"
    for _ in range(3):
        try:
            st = fileio.stat(p)
        except FileNotFoundError:
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _HELD.get(str(folder))
        if hit is not None and hit.stamp == stamp:
            return hit
        try:
            return _HELD.put(str(folder), _Table(folder, stamp, fileio.read_json(p)))
        except FileNotFoundError:
            continue
    return None


def _fits(T, M):
    """The table's slots are M's as far as both reach: else it is another grid and nothing of it can be read."""
    r = min(T.held, M.m)
    return bool(np.array_equal(np.asarray(T.slots[:r, 0]), np.asarray(M.starts[:r])) and np.array_equal(np.asarray(T.slots[:r, 1]), np.asarray(M.ends[:r])))


def _plan(T, M):
    """Each of M's names against the table: {i: (the slot it steps from, its row to continue or None for a new one, its row to copy before that slot or None, the slot its new cells are written
    from)}, the names to step; {} when every row is whole."""
    work = {}
    ids = {}

    def at(k):
        if k not in ids:
            ids[k] = W.read_ids(M, k).tobytes()
        return ids[k]
    for i, t in enumerate(M.ids):
        s = T.names.get(t) if T is not None else None
        if s is None:
            work[i] = (0, None, None, 0)
            continue
        row, k, r, id_k, id_r = s
        same_r = at(r)[i * 16:(i + 1) * 16] == id_r
        if same_r and r == M.m:
            continue
        if same_r:
            work[i] = (k, row, None, r)
        elif at(k)[i * 16:(i + 1) * 16] == id_k:
            work[i] = (k, None, row, k)
        else:
            work[i] = (0, None, None, 0)
    return work


def _new_lay(folder, T, M, wanted, built):
    """A new file, the names kept in it row by row from T: a slot grid that moved keeps none. -> (its json's state, the map writable, the slots writable)."""
    kept = {}
    fits = T is not None and _fits(T, M)
    if fits:
        kept = dict(T.names)
    room_n = len(kept) + wanted + max(64, (len(kept) + wanted) // 8)
    room_m = M.m + max(64, M.m // 8)
    if fits:
        room_m = max(room_m, T.held + max(64, T.held // 8))
    stem = "vals~%s" % built
    file = folder / (stem + ".bin")
    n_ = 0
    while file.exists():
        n_ += 1
        file = folder / ("%s-%d.bin" % (stem, n_))
    vals = np.memmap(file, dtype=np.float64, mode="w+", shape=(room_n, room_m))
    slots = np.memmap(file.with_suffix(".slots"), dtype=np.int64, mode="w+", shape=(room_m, 2))
    names = {}
    if fits:
        slots[:T.held] = T.slots[:T.held]
        for new, (t, s) in enumerate(kept.items()):
            vals[new, :s[2]] = T.vals[s[0], :s[2]]
            names[t] = (new, s[1], s[2], s[3], s[4])
    return {"file": file.name, "shape": [room_n, room_m], "held": T.held if fits else 0, "names": names, "free": len(names), "machines": T.machines if fits else None}, vals, slots


def _save(folder, state, vals, slots, machines):
    """What has landed, the json last: the cells and slots flushed, the machines a new file - a reader on the older json never reads this save's - then the pointer; the machines' old file swept."""
    vals.flush()
    slots.flush()
    name = "machines~%d.%d.%d.pkl" % (os.getpid(), time.time_ns(), next(_SAVES))
    fileio.write_bytes(folder / name, pickle.dumps(machines, protocol=pickle.HIGHEST_PROTOCOL))
    was = state["machines"]
    state["machines"] = name
    fileio.write_json(folder / "table.json", {"file": state["file"], "shape": state["shape"], "held": state["held"], "free": state["free"], "machines": name,
                                              "names": {t: [s[0], s[1], s[2], s[3].hex(), s[4].hex()] for t, s in state["names"].items()}})
    if was and was != name:
        try:
            (folder / was).unlink()
        except OSError:
            pass


def _sweep_lays(folder, keep):
    """The value files table.json no longer names; one a process still maps is refused by Windows and left for a later sweep."""
    stem = Path(keep).stem
    for p in folder.glob("vals~*"):
        if p.stem != stem:
            try:
                p.unlink()
            except OSError:
                pass


def sweep(root=None, budget=None):
    """The tables least recently read, removed while the folder holds more than the budget. A table some process still maps loses what Windows lets go of and is
    laid again by its next reader. -> the folders removed."""
    root = Path(root or ROOT)
    budget = DISK_BYTES if budget is None else budget
    if not root.exists():
        return []
    seen = []
    for d in root.iterdir():
        if d.is_dir():
            sizes = [p.stat().st_size for p in d.iterdir() if p.is_file()]
            mark = d / "read"
            seen.append((mark.stat().st_mtime if mark.exists() else 0.0, sum(sizes), d))
    seen.sort(key=lambda x: x[0])
    total = sum(x[1] for x in seen)
    gone = []
    for _at, size, d in seen[:-1]:
        if total <= budget:
            break
        shutil.rmtree(d, ignore_errors=True)
        total -= size
        gone.append(d.name)
    return gone


def _make(folder, M, step, keep):
    """Under the table's lock: every name of M not whole stepped and laid, kept as each piece lands. -> the table as it then stands."""
    import derivations as _dv
    T = _attach(folder)
    if T is not None and not _fits(T, M):
        T = None
    work = _plan(T, M)
    if not work:
        return T
    new_rows = sum(1 for w in work.values() if w[1] is None)
    fresh_lay = T is None or T.free + new_rows > T.shape[0] or M.m > T.shape[1]
    if fresh_lay:
        prior = _attach(folder)
        state, vals, slots = _new_lay(folder, prior if prior is not None and _fits(prior, M) else None, M, new_rows, time.strftime("%Y%m%dT%H%M%S"))
        machines = dict(prior.machine_map()) if prior is not None and _fits(prior, M) else {}
        if prior is not None and _fits(prior, M):                # the rows moved in the new file: what the plan said of them holds by name
            work = {i: (w[0], state["names"][M.ids[i]][0] if w[1] is not None else None, state["names"][M.ids[i]][0] if w[2] is not None else None, w[3]) for i, w in work.items()}
    else:
        state = {"file": T.file, "shape": list(T.shape), "held": T.held, "names": dict(T.names), "free": T.free, "machines": T.machines}
        vals = np.memmap(folder / T.file, dtype=np.float64, mode="r+", shape=T.shape)
        slots = np.memmap((folder / T.file).with_suffix(".slots"), dtype=np.int64, mode="r+", shape=(T.shape[1], 2))
        machines = dict(T.machine_map())
    slots[state["held"]:M.m, 0] = np.asarray(M.starts[state["held"]:M.m], dtype=np.int64)
    slots[state["held"]:M.m, 1] = np.asarray(M.ends[state["held"]:M.m], dtype=np.int64)
    ids_m = W.read_ids(M, M.m).tobytes()
    order = sorted(work)
    done = 0
    try:
        for p0 in range(0, len(order), PIECE):
            _dv.tick(done, len(order))
            idx = order[p0:p0 + PIECE]
            sub = M.take(idx)
            begin = [work[i][0] for i in idx]
            start = [machines[M.ids[i]][0] if work[i][0] > 0 else None for i in idx]
            k_now = max(int(keep), max(begin))                  # the piece's machines kept here: never before where one already stood
            v1, at_k = step(sub, start, begin, k_now)
            v2, at_r = step(sub, at_k, [k_now] * len(idx), M.m)
            ids_k = W.read_ids(M, k_now).tobytes()
            for x, i in enumerate(idx):
                t = M.ids[i]
                b, row, old, write = work[i]
                if row is None:
                    row = state["free"]
                    state["free"] += 1
                if old is not None:
                    vals[row, :b] = vals[old, :b]
                if write < k_now:
                    vals[row, write:k_now] = v1[x, write:k_now]
                lo = max(write, k_now)
                vals[row, lo:M.m] = v2[x, lo:M.m]
                state["names"][t] = (row, k_now, M.m, ids_k[i * 16:(i + 1) * 16], ids_m[i * 16:(i + 1) * 16])
                machines[t] = [at_k[x], at_r[x]]
            done += len(idx)
    finally:
        if done:
            state["held"] = max(state["held"], M.m)              # a name's r is its own: a slot grid laid through M.m is what any row may read up to
            _save(folder, state, vals, slots, machines)
    del vals, slots
    if fresh_lay:
        _sweep_lays(folder, state["file"])
    return _attach(folder)


class Read:
    """A set's read of a table: its names' rows, each whole through M's last slot."""
    __slots__ = ("T", "M", "vals", "step")

    def __init__(self, T, M, step):
        self.T, self.M, self.step = T, M, step
        self.vals = Rows(T.vals, [T.names[t][0] for t in M.ids], M.m)

    def after(self):
        """Each of M's names' machine after M's last slot, in M's order: stepped on as copies, never touched. Its save swept under it (the table has moved on since this read): the table as it stands
        when every row there is still whole through M's last slot, else stepped here from nothing."""
        M = self.M
        try:
            got = self.T.machine_map()
        except FileNotFoundError:
            now = _attach(self.T.folder)
            if now is None or not _fits(now, M) or _plan(now, M):
                return self.step(M, [None] * M.n, [0] * M.n, M.m)[1]
            got = now.machine_map()
        return [got[t][1] for t in M.ids]


def read(key, M, step, keep, root=None):
    """THE READ (see the module's doc): `key` the line, its size, its parts and its machine's code; `M` the matrix of the names asked over the candles the store can no
    longer write; `keep` the slot of M each row's machine is kept at. -> a Read; None when M stops before the table does, a reader behind the table steps for itself."""
    import derivations as _dv
    folder = _folder(key, root or ROOT)
    T = _attach(folder)
    if T is not None and M.m < T.held and _fits(T, M):
        return None
    if T is None or not _fits(T, M) or _plan(T, M):
        folder.mkdir(parents=True, exist_ok=True)
        with fileio.FileLock(folder / "lock", wait=None, check=_dv.check):
            T = _make(folder, M, step, keep)
        if str(folder) not in _MARKED and (root or ROOT) == ROOT:
            sweep(root)
    if str(folder) not in _MARKED:
        _MARKED.add(str(folder))
        (folder / "read").touch()
    return Read(T, M, step)


# ---------------------------------------------------------------- the rig: a hand world, a running sum for a machine, every value against one whole stepping ----------------
class _Sum:
    """A rig's machine: the running sum of a name's closes (a NaN candle adds nothing), so a value holds every candle before it and a wrong start shows."""

    def __init__(self):
        self.total = 0.0

    def step(self, x):
        if x == x:
            self.total += x
        return self.total


COUNT = {"steps": 0}


def _step(M, start, begin, stop):
    """The rig's maker, counting its steps."""
    import copy
    out = np.full((M.n, M.m), np.nan)
    after = []
    closes = M.vals("c", 0, M.m, masked=False)
    for i in range(M.n):
        m_ = copy.deepcopy(start[i]) if start[i] is not None else _Sum()
        for j in range(begin[i], stop):
            COUNT["steps"] += 1
            out[i, j] = m_.step(float(closes[i, j]))
        after.append(m_)
    return out, after


def _hand(names, upto, change=None):
    """A hand world: each name's closes over the first `upto` of forty hourly slots; `change` {(name, slot): close} moved."""
    starts = np.arange(40, dtype=np.int64)[:upto] * 3600 * 10 ** 9 + 10 ** 18
    cols = {f: np.zeros((len(names), upto)) for f in W.FIELDS}
    for x, t in enumerate(names):
        cols["c"][x] = (1 + sum(ord(c) for c in t)) * (1 + np.arange(upto, dtype=np.float64))
    for (t, j), v in (change or {}).items():
        cols["c"][names.index(t), j] = v
    return W.hand(names, starts, starts + 3600 * 10 ** 9, cols, np.ones((len(names), upto), dtype=bool))(None, None, None, "1D", int(starts[0]), int(starts[-1]) + 3600 * 10 ** 9, None)


def _whole(M):
    return _step(M, [None] * M.n, [0] * M.n, M.m)[0]


CHILD = """
import json, sys
sys.path.insert(0, {lib!r})
import numpy as np
import tables as TB
from pathlib import Path
root, wait = Path({root!r}), {wait!r}
M = TB._hand(["AA", "BB", "CC"], 20)
if wait:
    step = lambda *a: (__import__("time").sleep(wait), TB._step(*a))[1]
else:
    step = TB._step
R = TB.read("rig", M, step, 12, root)
print(json.dumps({{"steps": TB.COUNT["steps"], "same": bool(np.array_equal(np.asarray(R.vals), TB._whole(M))), "sum": R.after()[1].total}}))
"""


def _child(root, wait=0.0):
    env_ = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.Popen([sys.executable, "-c", CHILD.format(lib=str(Path(__file__).resolve().parent), root=str(root), wait=wait)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env_)


def _selftest():
    import json
    import tempfile
    import derivations as _dv
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    td = Path(tempfile.mkdtemp(prefix="orchard-tables-"))
    try:
        names = ["AA", "BB", "CC"]

        def ask(M, key="rig", keep=12, root=td):
            COUNT["steps"] = 0
            R_ = read(key, M, _step, keep, root)
            return R_, COUNT["steps"]
        M0 = _hand(names, 20)
        R0, n0 = ask(M0)
        F0 = _folder("rig", td)
        file0 = R0.T.file
        chk("A FIRST MAKING steps every candle once and equals one whole stepping", n0 == 3 * 20 and np.array_equal(np.asarray(R0.vals), _whole(M0)), n0)
        _HELD.clear()
        R1, n1 = ask(_hand(names, 20))
        chk("READ BACK WITH NOTHING IN MEMORY: nothing stepped, the values to the bit, the machines where they stood",
            n1 == 0 and np.array_equal(np.asarray(R1.vals), _whole(M0)) and [m_.total for m_ in R1.after()] == [float(v) for v in _whole(M0)[:, -1]], n1)
        mt0 = (F0 / "table.json").stat().st_mtime_ns
        c0 = _child(td)
        out0, err0 = c0.communicate(timeout=120)
        rep0 = json.loads(out0.strip().splitlines()[-1]) if out0.strip() else {"err": err0[-400:]}
        chk("A SECOND PROCESS: reads what the first laid, steps nothing, writes nothing", rep0.get("steps") == 0 and rep0.get("same") is True and (F0 / "table.json").stat().st_mtime_ns == mt0, rep0)
        chk("A SET IS A VIEW: another set's names over the same line read the rows there, a name new to the table alone is stepped, in one file",
            True, "")
        R_two, n_two = ask(_hand(["CC", "AA", "DD"], 20))
        chk("...its order its own, its values the whole stepping's, only DD stepped", n_two == 20 and np.array_equal(np.asarray(R_two.vals), _whole(_hand(["CC", "AA", "DD"], 20))) and R_two.T.file == file0, n_two)
        M_more = _hand(names, 26)
        held_old = Read(R1.T, M0, _step)
        R2, n2 = ask(M_more, keep=18)
        chk("NEW CANDLES: each name steps on from its machine at k (12) through the new end - no more - in the same file; the kept moment moves to 18",
            n2 == 3 * (26 - 12) and np.array_equal(np.asarray(R2.vals), _whole(M_more)) and R2.T.file == file0 and R2.T.names["AA"][1] == 18 and R2.T.names["AA"][2] == 26, n2)
        chk("...A READER HOLDING THE OLDER VIEW reads its own candles unchanged through the same file", np.array_equal(np.asarray(held_old.vals), _whole(M0)))
        behind, _ = ask(M0, keep=12)
        chk("A READER BEHIND THE TABLE (fewer candles than it holds): none for it, it steps for itself; the table does not go back", behind is None and _attach(F0).held == 26)
        M_late = _hand(names, 26, {("BB", 22): 999.0})
        row_was = R2.T.names["BB"][0]
        held_before = Read(R2.T, M_more, _step)
        R3, n3 = ask(M_late, keep=18)
        chk("A CANDLE AFTER k MOVED: that name alone steps from its machine at k into a new row, the old cells copied; the others read whole",
            n3 == 26 - 18 and np.array_equal(np.asarray(R3.vals), _whole(M_late)) and R3.T.names["BB"][0] != row_was and R3.T.file == file0, n3)
        chk("...NO READER SEES A HALF-WRITTEN ROW: one holding the earlier json reads the row it was given, whole and as it stood", np.array_equal(np.asarray(held_before.vals), _whole(M_more)))
        _HELD.clear()
        fresh_before = Read(R2.T, M_more, _step)
        fresh_before.T._machines = None
        machines_gone = fresh_before.after()
        chk("...ITS MACHINES SWEPT UNDER IT (each save its own file; the table moved on): a reader on the older json never reads a newer save's machines - it steps for itself, its machines after its own last candle",
            [m_.total for m_ in machines_gone] == [float(v) for v in _whole(M_more)[:, -1]] and R2.T.machines != R3.T.machines and not (F0 / R2.T.machines).exists(), (R2.T.machines, R3.T.machines))
        del fresh_before
        M_old = _hand(names, 26, {("BB", 22): 999.0, ("CC", 3): -5.0})
        R4, n4 = ask(M_old, keep=18)
        chk("A CANDLE BEFORE k MOVED (a split, a logged fix): that name alone steps from its first candle", n4 == 26 and np.array_equal(np.asarray(R4.vals), _whole(M_old)), n4)
        _HELD.clear()
        R5, n5 = ask(_hand(names, 26, {("BB", 22): 999.0, ("CC", 3): -5.0}), keep=18)
        chk("A NEW WORLD WITH THE SAME CANDLES costs nothing: nothing stepped, whatever else moved", n5 == 0, n5)
        M_gone = _hand(["AA", "CC"], 26, {("CC", 3): -5.0})
        R6, n6 = ask(M_gone, keep=18)
        chk("A GONE MEMBER is simply not asked: its row stands, the others read whole", n6 == 0 and np.array_equal(np.asarray(R6.vals), _whole(M_gone)) and "BB" in R6.T.names, n6)
        # the swap under a reader: a table whose rows ran out is laid again as a new file
        T_full = _attach(F0)
        room_left = T_full.shape[0] - T_full.free
        many = [("N%03d" % x) for x in range(room_left + 5)]
        held_swap = Read(T_full, M_gone, _step)
        R7, n7 = ask(_hand(["AA", "CC"] + many, 26, {("CC", 3): -5.0}), keep=18)
        files_after = sorted(p.name for p in F0.glob("vals~*.bin"))
        chk("ROWS RUN OUT: A NEW FILE, the json naming it last, the names kept by name with nothing stepped but the new ones",
            R7.T.file != file0 and n7 == 26 * len(many) and np.array_equal(np.asarray(R7.vals), _whole(_hand(["AA", "CC"] + many, 26, {("CC", 3): -5.0}))), (R7.T.file, n7))
        chk("...THE OLD MAP UNDER A READER: it still reads its values; Windows refuses the sweep of the file it maps, so the file stands",
            np.array_equal(np.asarray(held_swap.vals), _whole(M_gone)) and (os.name != "nt" or file0 in files_after), files_after)
        del held_swap, held_old, held_before, T_full, R0, R1, R2, R3, R4, R5, R6, R_two, machines_gone
        _HELD.clear()
        import gc
        gc.collect()
        _sweep_lays(F0, R7.T.file)
        chk("...ONCE IT LETS GO the next sweep takes the old file and its slots; the named pair stands",
            sorted(p.name for p in F0.glob("vals~*")) == sorted([R7.T.file, Path(R7.T.file).with_suffix(".slots").name]), sorted(p.name for p in F0.glob("vals~*")))
        # another grid, another code
        M_grid = _hand(names, 10)
        M_grid.starts = M_grid.starts + 1
        M_grid.ends = M_grid.ends + 1
        C_before = _attach(F0).file
        R8, n8 = ask(M_grid, keep=4)
        chk("THE SLOTS MOVED: nothing of the table can be read, a new file laid whole", n8 == 3 * 10 and R8.T.file != C_before, (n8, R8.T.file))
        R9, n9 = ask(_hand(names, 20), key=("rig", "another code"))
        chk("ANOTHER CODE reads nothing: its own table, stepped whole", n9 == 3 * 20 and _folder(("rig", "another code"), td) != F0)
        # a cancelled ask keeps what landed
        many2 = [("M%03d" % x) for x in range(PIECE * 2 + 5)]
        M_c = _hand(many2, 12)
        calls = []
        was = _dv.tick

        def tick_stop(done, total):
            calls.append(done)
            if done >= PIECE:
                raise _dv.JobCancelled("rig", None)
        _dv.tick = tick_stop
        COUNT["steps"] = 0
        cancelled = False
        try:
            read(("rig", "cancel"), M_c, _step, 6, td)
        except _dv.JobCancelled:
            cancelled = True
        finally:
            _dv.tick = was
        first_part = COUNT["steps"]
        R_c, n_c = ask(M_c, key=("rig", "cancel"), keep=6)
        chk("AN ASK CANCELLED HALF WAY keeps its finished rows and lets go of the lock: the next ask makes only the rest, and the whole is the whole stepping",
            cancelled and first_part == PIECE * 12 and n_c == (len(many2) - PIECE) * 12 and np.array_equal(np.asarray(R_c.vals), _whole(M_c)), (cancelled, first_part, n_c))
        # many viewers, one making
        M_v = _hand(names, 20)
        COUNT["steps"] = 0
        got = []

        def viewer():
            got.append(read(("rig", "viewers"), M_v, _step, 12, td))
        ts = [threading.Thread(target=viewer) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        chk("EIGHT VIEWERS AT ONCE: one making, every one of them the whole stepping", COUNT["steps"] == 60 and len(got) == 8 and all(np.array_equal(np.asarray(g.vals), _whole(M_v)) for g in got), COUNT["steps"])
        # two processes making at once
        td2 = Path(tempfile.mkdtemp(prefix="orchard-tables-two-"))
        a_, b_ = _child(td2, 0.3), _child(td2, 0.3)
        out_a, err_a = a_.communicate(timeout=120)
        out_b, err_b = b_.communicate(timeout=120)
        rep_a = json.loads(out_a.strip().splitlines()[-1]) if out_a.strip() else {"err": err_a[-400:]}
        rep_b = json.loads(out_b.strip().splitlines()[-1]) if out_b.strip() else {"err": err_b[-400:]}
        chk("TWO PROCESSES MAKING AT ONCE: one lays it, the other waits on the lock and steps nothing, both the whole stepping", sorted([rep_a.get("steps"), rep_b.get("steps")]) == [0, 60] and rep_a.get("same") and rep_b.get("same"), (rep_a, rep_b))
        shutil.rmtree(td2, ignore_errors=True)
        # the view reads as the array would
        arr = np.array(R_c.vals)
        mm_rows = R_c.vals
        mask = np.zeros(mm_rows.shape[0], dtype=bool)
        mask[[1, 5]] = True
        chk("THE VIEW READS AS AN ARRAY: a row, a column, a cell, a mask, rows at their own slots, a slice, arithmetic, a comparison, np.where; no copy of a row",
            np.array_equal(mm_rows[3], arr[3]) and np.array_equal(mm_rows[:, 7], arr[:, 7]) and mm_rows[2, 4] == arr[2, 4] and np.array_equal(mm_rows[mask, 7], arr[mask, 7])
            and np.array_equal(mm_rows[np.array([0, 2]), np.array([3, 4])], arr[np.array([0, 2]), np.array([3, 4])]) and np.array_equal(mm_rows[:, 2:5], arr[:, 2:5])
            and np.array_equal(mm_rows[2, np.array([1, 3])], arr[2, np.array([1, 3])]) and np.array_equal(mm_rows + 1.0, arr + 1.0) and np.array_equal(mm_rows > arr[0, 0], arr > arr[0, 0])
            and np.array_equal(np.where(arr > 0, mm_rows, np.nan), np.where(arr > 0, arr, np.nan)) and mm_rows.shape == arr.shape and len(mm_rows) == len(arr) and mm_rows[:, -1][0] == arr[:, -1][0]
            and np.array_equal(np.hstack([mm_rows, np.ones((len(arr), 1))]), np.hstack([arr, np.ones((len(arr), 1))])) and np.isnan(mm_rows).sum() == np.isnan(arr).sum() and mm_rows.nbytes == 0)
        tail = np.arange(len(arr) * 3, dtype=np.float64).reshape(len(arr), 3) + 0.25
        tail[1, 1] = np.nan
        wt = mm_rows.with_tail(tail)
        all_ = np.hstack([arr, tail])
        m_ = arr.shape[1]
        rows_ = np.array([0, 2, 5])
        same = lambda x, y: np.array_equal(x, y, equal_nan=True)
        seam = {"a column before": same(wt[:, m_ - 1], all_[:, m_ - 1]), "a column after": same(wt[:, m_], all_[:, m_]), "the last column": same(wt[:, -1], all_[:, -1]),
                "a cell": wt[1, m_ + 2] == all_[1, m_ + 2], "a row whole": same(wt[3], all_[3]), "a slice over the seam": same(wt[:, m_ - 2:m_ + 2], all_[:, m_ - 2:m_ + 2]),
                "a mask after": same(wt[mask, m_ + 1], all_[mask, m_ + 1]), "a mask before": same(wt[mask, m_ - 1], all_[mask, m_ - 1]),
                "rows and slots in pairs": same(wt[rows_, np.array([1, m_, m_ + 2])], all_[rows_, np.array([1, m_, m_ + 2])]),
                "one row at slots on both sides": same(wt[2, np.array([0, m_ - 1, m_])], all_[2, np.array([0, m_ - 1, m_])]), "used whole": same(np.asarray(wt), all_),
                "rows at one slot after": same(wt[rows_, m_], all_[rows_, m_]), "an integer array at one slot": same(wt[np.array([0, 2]), m_ + 1], all_[np.array([0, 2]), m_ + 1]),
                "only the tail its own": wt.nbytes == tail.nbytes, "stacked": same(np.hstack([wt, tail]), np.hstack([all_, tail])), "a row slice": same(wt[1:4, :], all_[1:4, :]),
                "a row over the seam": same(wt[2, m_ - 1:], all_[2, m_ - 1:]), "the shape": wt.shape == all_.shape}
        chk("...WITH THE CANDLES AFTER THE FINAL ONES beside it: every read across the seam is the array's", all(seam.values()), [k for k, v in seam.items() if not v])
        ones = np.array([[True, False, True, False], [False, False, True, True], [True, True, False, False]])
        some = Rows(ones, [2, 0], 3, dtype=bool)
        chk("THE VIEW HOLDS ANY KIND OF CELL: a membership's booleans stay booleans, read by slice, column, row, any and whole; it holds nothing of its own",
            some.dtype == np.dtype(bool) and some[:, 1:3].tolist() == [[True, False], [False, True]] and some[:, 0].dtype == bool and some[:, 0].tolist() == [True, True] and some[1].tolist() == [True, False, True]
            and some.any(axis=1).tolist() == [True, True] and np.asarray(some).dtype == bool and np.asarray(some).tolist() == [[True, True, False], [True, False, True]] and some.nbytes == 0 and some.shape == (2, 3), np.asarray(some).tolist())
        # the budget
        td3 = Path(tempfile.mkdtemp(prefix="orchard-tables-sweep-"))
        for x, age in (("old", 100.0), ("mid", 200.0), ("new", 300.0)):
            (td3 / x).mkdir()
            (td3 / x / "vals~1.bin").write_bytes(b"0" * 1000)
            (td3 / x / "read").touch()
            os.utime(td3 / x / "read", (age, age))
        gone = sweep(td3, 2100)
        chk("THE BUDGET: past it the least recently read goes first, the newest always stays", gone == ["old"] and sorted(p.name for p in td3.iterdir()) == ["mid", "new"], gone)
        shutil.rmtree(td3, ignore_errors=True)
    finally:
        _HELD.clear()
        import gc
        gc.collect()
        shutil.rmtree(td, ignore_errors=True)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import tables as _self                               # the rig's machines pickled as this module's, so a second process can read them
    sys.exit(0 if _self._selftest() else 1)
