# -*- coding: utf-8 -*-
"""THE MACHINE'S KEEPER: A KEPT FILE IS REMOVED FOR ONE REASON, THE DISK NEEDS ITS ROOM.

What a kept file is: a kept derivation is a pure function's answer, keyed by what it read (paths.KEPT_KINDS). Removing one changes
nothing but the time of its next making, so its age is no reason at all, and neither is a budget.
Who removes: the supervisor, one remover on the machine for every kept folder of every instance (paths.KEPT_ROOTS), so two servers
never delete under each other - and never inside an ask: make_room refuses a thread that holds an ask's job (derivations.current).
When: only when the disk's free room is under what the machine's next large write needs - the bytes the last laying wrote
(world.last_lay), a measured fact.
What goes first: the least recently read. The file system keeps each file's last access (NTFS, to the hour: a read moves it once
it is an hour old); the keeper's own walk only stats, which moves nothing. A file no key reaches is never read, so it goes first by
the same rule - there is no second rule for 'dead'. An entry is a file of a kind's folder, or a folder in it (a line's table,
tables.py: read when any file in it was), removed whole, with its locks' files (paths.kept_lock: a lock's file is where processes
meet, so it stands while its kept file stands and goes with it, each one only when it is free). A name beginning with paths.KEPT_MEMORY is memory, not a derivation, and
is no entry. A file a process holds open or maps is refused by Windows and passed over. The removing stops the moment the disk
has the room, not one entry later.

  entries(roots)                        [(last read, bytes, path)], least recently read first
  make_room(roots, free, need, log)     the least recently read removed until free() >= need -> [(path, bytes given back)]

Run: python keeper.py (the rig); python keeper.py --measure (the walk over the machine's kept roots: read only, nothing removed)."""
import glob
import os
import shutil
import sys
import time
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import fileio
import paths


class InAnAsk(RuntimeError):
    """The keeper asked to remove inside an ask's job: an ask never waits on it."""


def _in_an_ask():
    """Does this thread hold an ask's job? A process that never loaded the job layer holds none (the supervisor)."""
    dv = sys.modules.get("derivations")
    return dv is not None and dv.current() is not None


def _entry(e):
    """(last read, bytes) of an entry of a kind's folder: a file's own; a folder's its files' latest read and their sum."""
    if e.is_dir(follow_symlinks=False):
        at, n = 0.0, 0
        for dp, _dn, fn in os.walk(e.path):
            for f in fn:
                try:
                    st = os.stat(os.path.join(dp, f))
                except FileNotFoundError:
                    continue
                at = max(at, st.st_atime)
                n += st.st_size
        return at, n
    st = e.stat(follow_symlinks=False)
    return st.st_atime, st.st_size


def entries(roots, kinds=None):
    """Every entry of every kept kind's folder under `roots`, least recently read first: [(last read, bytes, path)]. An entry is a kept
    file (or folder) with its locks (paths.kept_lock: one entry, its last read the latest of them, its bytes their sum); a lock whose kept
    file is not there is that kept name's entry still."""
    kinds = paths.KEPT_KINDS if kinds is None else kinds
    out = []
    for root in roots:
        for kind in kinds:
            d = Path(root) / kind
            if not d.is_dir():
                continue
            named = {}
            with os.scandir(d) as it:
                for e in it:
                    name = paths.kept_lock_of(e.name) or e.name
                    if name.startswith(paths.KEPT_MEMORY):
                        continue
                    named.setdefault(name, []).append(e)
            for name, es in named.items():
                at, n, seen = 0.0, 0, False
                for e in es:
                    try:
                        a_, n_ = _entry(e)
                    except FileNotFoundError:
                        continue
                    at, n, seen = max(at, a_), n + n_, True
                if seen:
                    out.append((at, n, d / name))
    out.sort(key=lambda x: (x[0], str(x[2])))
    return out


def _locks(p):
    """The locks' files of the kept file (or folder) at `p` that stand (paths.kept_lock)."""
    return [q for q in p.parent.glob(glob.escape(p.name) + ".*") if paths.kept_lock_of(q.name) == p.name]


def _remove(p):
    """The entry removed: the kept file (or folder), then each of its locks found free - a lock's file goes with its kept file and never
    before it (one held is its holder's, and the next turn's). -> the bytes it gave the disk, None when nothing of it was removed."""
    took = p.exists()
    back = _removed(p)
    if back is None:
        return None                                       # the kept file refused: its locks stand with it
    for q in _locks(p):
        if fileio.held(q):
            continue
        b = _removed(q)
        if b is not None:
            back, took = back + b, True
    return back if took else None


def _removed(p):
    """One file or folder removed: the bytes it gave the disk (a file's when it was its last name, nothing while another name stands), 0 when
    it is not there, None when refused."""
    if p.is_dir():
        files = []
        for dp, _dn, fn in os.walk(p):
            for f in fn:
                q = os.path.join(dp, f)
                try:
                    st = os.stat(q)
                except FileNotFoundError:
                    continue
                files.append((q, st.st_size if st.st_nlink <= 1 else 0))
        shutil.rmtree(p, ignore_errors=True)
        back = sum(n for q, n in files if not os.path.exists(q))
        return back if back or not p.exists() else None
    try:
        st = os.stat(p)
        os.unlink(p)
    except FileNotFoundError:
        return 0
    except OSError:
        return None                                       # held open or mapped by a process: Windows refuses
    return st.st_size if st.st_nlink <= 1 else 0


def make_room(roots, free, need, log=print, kinds=None):
    """THE KEEPER'S TURN: nothing while free() >= need (not one file stat); else the least recently read entries removed, the disk read again before each, until it
    has the room. -> [(path, bytes given back)]. Refused inside an ask's job (InAnAsk)."""
    if _in_an_ask():
        raise InAnAsk("the keeper never runs inside an ask: removing is the supervisor's, on the machine's clock")
    if free() >= need:
        return []
    t0 = time.time()
    gone = []
    for _at, _n, p in entries(roots, kinds):
        if free() >= need:
            break
        back = _remove(p)
        if back is not None:
            gone.append((p, back))
    log("the keeper: %d kept entries removed, %.2f GB given back, in %.1f s; %.1f GB free, %.1f GB needed (the last laying's)"
        % (len(gone), sum(b for _p, b in gone) / 1e9, time.time() - t0, free() / 1e9, need / 1e9))
    return gone


def measure():
    """THE WALK, MEASURED, read only: the machine's kept roots - each kind's count and bytes, the walk's seconds, the disk's free room and the need."""
    import world
    t0 = time.time()
    es = entries(paths.KEPT_ROOTS)
    secs = time.time() - t0
    by = {}
    for _at, n, p in es:
        k = (p.parent.parent.name, p.parent.name)
        c, b = by.get(k, (0, 0))
        by[k] = (c + 1, b + n)
    for (root, kind), (c, b) in sorted(by.items()):
        print("  %-10s %-16s %8d entries %8.2f GB" % (root, kind, c, b / 1e9))
    lay = world.last_lay()
    print("the walk: %d entries, %.2f GB, %.1f s; free %.1f GB; need %s" % (len(es), sum(n for _a, n, _p in es) / 1e9, secs, shutil.disk_usage(str(paths.LOCAL)).free / 1e9,
                                                                            "none (no lay)" if lay is None else "%.2f GB (%s, built %s)" % (lay["bytes"] / 1e9, lay["file"], lay["built"])))
    if es:
        print("least recently read: %s %s" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(es[0][0])), es[0][2]))


def _selftest():
    import scratch
    fails = []

    def chk(name, ok, detail=""):
        print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- %s" % (detail,)))
        if not ok:
            fails.append(name)
    td = Path(scratch.folder(prefix="orchard-keeper-"))
    try:
        root, other = td / "kept", td / "proving"
        now = time.time()

        def put(p, n, hours_ago):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * n)
            t = now - hours_ago * 3600
            os.utime(p, (t, t))
        put(root / "comove_by_id" / "wtree_a.json", 100, 50)            # read 50 hours ago
        put(root / "comove_by_id" / "names_b.json", 100, 40)
        put(root / "comove_by_id" / (paths.KEPT_MEMORY + "c.json"), 100, 900)   # memory, the oldest of all: never an entry
        put(root / "runs" / "r1.pkl.123.456.tmp", 100, 60)              # a stopped process's half write: no key reaches it, never read
        put(root / "runs" / "r2.pkl", 100, 30)
        put(root / "tables" / "t1" / "vals~1.bin", 100, 70)             # a table: its oldest file 70 hours, its table.json read 2 hours ago
        put(root / "tables" / "t1" / "table.json", 100, 2)
        put(root / "world" / "1-day" / "@world~1.bin", 100, 1000)        # the machine's data, no kept kind: never the keeper's
        put(other / "groups" / "g1.npz", 100, 45)                       # another instance's kept root
        put(other / "store" / "1m" / "x.bin", 100, 1000)                # a retired location in a kept root: no kept kind
        roots = (root, other)
        def held():                                                     # the scratch disk's bytes in use: each file once, whatever names it has
            seen = {}
            for dp, _dn, fn in os.walk(td):
                for f in fn:
                    st = os.stat(os.path.join(dp, f))
                    seen[(st.st_dev, st.st_ino)] = st.st_size
            return sum(seen.values())
        disk = {"free": 0, "at": held()}

        def free():                                                     # the rigged reading: what the disk had free, plus what has left it since
            return disk["free"] + disk["at"] - held()

        def make(need):
            return make_room(roots, free, need, log=lambda s: None)
        walked = []
        was = globals()["entries"]
        globals()["entries"] = lambda *a, **k: (walked.append(1), was(*a, **k))[1]
        try:
            disk["free"] = 1000
            none = make(1000)
            chk("WITH ROOM NOTHING IS REMOVED: free 1000 of a need of 1000 - not one entry, not one file stat", none == [] and walked == [], (none, walked))
        finally:
            globals()["entries"] = was
        order = [p.relative_to(td).as_posix() for _a, _n, p in entries(roots)]
        chk("THE ORDER IS THE LAST READ: the never-read half write first (60 h), a co-move tree (50 h), another instance's group table (45 h), a registry (40 h), a run (30 h), "
            "the table whose json was read 2 h ago last, whatever its old file; the chains (memory) and the world and a retired folder are no entries",
            order == ["kept/runs/r1.pkl.123.456.tmp", "kept/comove_by_id/wtree_a.json", "proving/groups/g1.npz", "kept/comove_by_id/names_b.json", "kept/runs/r2.pkl", "kept/tables/t1"], order)
        disk["free"] = 0
        got = make(250)
        chk("WITHOUT ROOM THE LEAST RECENTLY READ GO UNTIL THERE IS ROOM, AND NOT ONE MORE: a need of 250 with nothing free takes three entries of 100, the oldest three",
            [p.relative_to(td).as_posix() for p, _b in got] == ["kept/runs/r1.pkl.123.456.tmp", "kept/comove_by_id/wtree_a.json", "proving/groups/g1.npz"] and free() == 300
            and (root / "comove_by_id" / "names_b.json").exists(), (got, free()))
        if os.name == "nt":
            holder = open(root / "comove_by_id" / "names_b.json", "rb")
            try:
                got2 = make(400)
            finally:
                holder.close()
            chk("A FILE A PROCESS HOLDS IS PASSED OVER (Windows refuses), the next least recently read taken in its place",
                [p.relative_to(td).as_posix() for p, _b in got2] == ["kept/runs/r2.pkl"] and (root / "comove_by_id" / "names_b.json").exists() and free() == 400, (got2, free()))
            got3 = make(600)
            chk("...A FOLDER IS ONE ENTRY: the table goes whole, its bytes all given back", [p.relative_to(td).as_posix() for p, _b in got3] == ["kept/comove_by_id/names_b.json", "kept/tables/t1"]
                and not (root / "tables" / "t1").exists() and free() == 700, (got3, free()))
        chk("...MEMORY AND WHAT IS NO KEPT KIND STAND, however old: the chains, the world's file, a retired folder",
            (root / "comove_by_id" / (paths.KEPT_MEMORY + "c.json")).exists() and (root / "world" / "1-day" / "@world~1.bin").exists() and (other / "store" / "1m" / "x.bin").exists())
        a, b = root / "runs" / "same.pkl", other / "runs" / "same.pkl"
        put(a, 100, 80)
        b.parent.mkdir(parents=True, exist_ok=True)
        os.link(a, b)
        got4 = make(free() + 100)
        chk("A FILE WITH TWO NAMES GIVES THE DISK NOTHING UNTIL ITS LAST NAME GOES: both names taken for 100 bytes of room, the first saying none given back",
            [(p.relative_to(td).as_posix(), n) for p, n in got4] == [("kept/runs/same.pkl", 0), ("proving/runs/same.pkl", 100)], got4)
        # A KEPT FILE'S LOCKS GO WITH IT (2026-12-16): its making's and a want's lock are one entry with it, never one of their own; removed,
        # it takes each lock found free and leaves one held; a lock whose kept file is not there (a making that never kept) is that name's entry
        import fileio
        k1 = root / "runs" / "k1.pkl"
        put(k1, 100, 90)
        put(paths.kept_lock(k1), 1, 1)
        put(paths.kept_lock(k1, 4242), 1, 1)
        k2 = root / "runs" / "k2.pkl"
        put(paths.kept_lock(k2), 1, 95)
        put(root / "runs" / "k3.pkl", 100, 85)
        put(paths.kept_lock(root / "runs" / "k3.pkl"), 1, 85)
        listed = [p.relative_to(td).as_posix() for _a, _n, p in entries((root,), kinds=("runs",))]
        chk("A KEPT FILE'S LOCKS ARE ONE ENTRY WITH IT: no lock listed on its own, the entry read when its latest file was (k1's lock taken an hour ago); a lock with no kept file is its name's",
            listed == ["kept/runs/k2.pkl", "kept/runs/k3.pkl", "kept/runs/k1.pkl"], listed)
        with fileio.FileLock(paths.kept_lock(root / "runs" / "k3.pkl")):
            got5 = make(free() + 102)
            left5 = sorted(q.name for q in (root / "runs").iterdir())
        chk("...REMOVED, A KEPT FILE TAKES ITS FREE LOCKS WITH IT AND LEAVES ONE HELD: the lone lock goes as its entry, k3 goes and its held lock stands, k1 goes with its making's and its want's lock",
            [p.name for p, _b in got5] == ["k2.pkl", "k3.pkl", "k1.pkl"] and left5 == ["k3.pkl.making"], (got5, left5))
        got6 = make(free() + 1)
        chk("...a held lock left behind is its kept name's entry, removed at its turn once free", [p.name for p, _b in got6] == ["k3.pkl"] and not any((root / "runs").iterdir()), got6)
        # A READ MOVES THE LAST ACCESS: a kept file an hour old and more, read through the readers the kept kinds read with (fileio's json, numpy's load and map, a pickle), says the read
        import pickle
        import numpy as np
        import fileio
        rd = td / "reads"
        rd.mkdir()
        fileio.write_json(rd / "a.json", {"x": 1})
        np.save(rd / "b.npy", np.arange(4))
        (rd / "c.bin").write_bytes(b"\0" * 64)
        (rd / "d.pkl").write_bytes(pickle.dumps({"x": 1}))
        (rd / "e.stat").write_bytes(b"x")
        old = now - 30 * 86400
        for q in rd.iterdir():
            os.utime(q, (old, old))
        fileio.read_json(rd / "a.json")
        np.load(rd / "b.npy")
        mm = np.memmap(rd / "c.bin", dtype=np.uint8, mode="r")
        int(mm[3])
        del mm
        pickle.loads((rd / "d.pkl").read_bytes())
        entries([td], kinds=("reads",))
        moved = {q.name: os.stat(q).st_atime > old + 86400 for q in rd.iterdir()}
        chk("A READ MOVES THE LAST ACCESS: a json, an array loaded, a file mapped, a pickle - each read moves its file's; the keeper's own walk (a stat) moves none",
            moved == {"a.json": True, "b.npy": True, "c.bin": True, "d.pkl": True, "e.stat": False}, moved)
        # NEVER INSIDE AN ASK: called from a reader on purpose, the keeper refuses
        import derivations as dv
        dv._TL.job = "a reader's ask"
        try:
            refused = False
            try:
                make_room(roots, lambda: 0, 1, log=lambda s: None)
            except InAnAsk:
                refused = True
        finally:
            dv._TL.job = None
        chk("NEVER INSIDE AN ASK: called from a thread holding an ask's job, the keeper refuses before it reads the disk", refused)
        kinds_ok = True
        try:
            paths.kept_dir("no_such_kind")
            kinds_ok = False
        except ValueError:
            pass
        chk("A KEPT FOLDER THE KEEPER DOES NOT WALK CANNOT BE MADE: paths.kept_dir names a kept kind or refuses", kinds_ok and paths.kept_dir("runs") == paths.KEPT / "runs")
    finally:
        shutil.rmtree(td, ignore_errors=True)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if "--measure" in sys.argv:
        measure()
    else:
        sys.exit(0 if _selftest() else 1)
