"""THE KEPT RUNS (2026-10-11): a strategy's run, started at its series' first candle,
is kept as it stood a few trading days before the data's end and continued from there when it is asked again - the engine never looks
ahead, so the run to a later moment begins with the run to an earlier one, decision for decision (simulate.Run).

Where it is kept: at its last decision before the start of the trading day BACK days before the last one its data reaches - the newest
seven are asked of Polygon again every hour (ingest RECENT), so their candles still change; older ones change only when the store logs
a fix (candle_store.fix_seq / fixes_since: a session it held, or one before its newest, put again). A kept run is continued only while
no fix touched a file it read (Source.files) before the moment it was kept at; otherwise it starts again. A run that stopped is never
kept. Kept in memory and on disk (paths.DERIVED / "runs"), each under the fingerprint of the engine's code: a change of code never
continues a run the old code made.

  go(key, make, source, end=None)   the runs make() builds (simulate.Run each), carried as far as `source`'s data reaches - continued
                                    from the kept ones when they still hold. Returns the runs.
  load / holds / put                an entry kept under a key ({key, code, seq, keep_at, files, ...}), whether it still holds, keeping
                                    one - what an indicator kept the same way uses (indicators._kept_values).

Run: python kept.py (rigs)."""
import hashlib
import os
import pickle
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

import candle_store as cs
import exchange_time as XT
import fileio
import paths

BACK = 8                                         # trading days before the data's last one a run is kept at (the newest seven are asked again hourly)
_MEM = OrderedDict()                             # key -> the entry, the newest last
_MEM_MAX = 48
_DISK_BYTES = 4 * 1024 ** 3                       # what the kept runs may take on disk: beyond it the least recently written go (a run of years at 15 minutes is ~9 MB)
_LOCK = threading.Lock()


def _fingerprint():
    """The engine's code as it stands: every library module's bytes."""
    h = hashlib.sha1()
    for p in sorted(Path(__file__).resolve().parent.rglob("*.py")):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


CODE = _fingerprint()


def _root(root=None):
    return Path(root) if root is not None else paths.DERIVED / "runs"


def _path(key, root=None):
    return _root(root) / (hashlib.sha1(repr((CODE, key)).encode("utf-8")).hexdigest() + ".pkl")


def load(key, root=None):
    mk = (str(_root(root)), key)                               # the folder it is kept in: a rig's data never answers for the real data
    with _LOCK:
        hit = _MEM.get(mk)
        if hit is not None:
            _MEM.move_to_end(mk)
            return hit
    p = _path(key, root)
    try:
        entry = pickle.loads(fileio.read_bytes(p))
    except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError):
        return None
    if entry.get("code") != CODE or entry.get("key") != key:
        return None
    with _LOCK:
        _MEM[mk] = entry
        while len(_MEM) > _MEM_MAX:
            _MEM.popitem(last=False)
    return entry


def put(key, entry, root=None):
    with _LOCK:
        _MEM[(str(_root(root)), key)] = entry
        while len(_MEM) > _MEM_MAX:
            _MEM.popitem(last=False)
    d = _root(root)
    d.mkdir(parents=True, exist_ok=True)
    p = _path(key, root)
    tmp = p.with_name(p.name + ".%d.%d.tmp" % (os.getpid(), threading.get_ident()))
    tmp.write_bytes(pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL))
    fileio.replace(tmp, p)
    files = sorted(((q.stat().st_mtime, q.stat().st_size, q) for q in d.glob("*.pkl")), key=lambda x: x[0])
    total = sum(x[1] for x in files)
    for _mt, size, q in files[:-1]:
        if total <= _DISK_BYTES:
            break
        try:
            q.unlink()
            total -= size
        except OSError:
            pass


def holds(entry, cal, store=None):
    """Does a kept entry still hold: no fix logged since it was made touched a file it read, at a session before the day it was kept at."""
    day = cal.dates[int(np.searchsorted(XT.day_parts(cal)[0], entry["keep_at"], side="right")) - 1]
    for f in cs.fixes_since(entry["seq"], store):
        if (f["size"], f["scope"]) in entry["files"] and f["first"] < day:
            return False
    return True


def keep_moment(cal, latest):
    """The moment a run is kept at, for data reaching `latest`: the start of the trading day BACK days before the last one it reaches."""
    pre = XT.day_parts(cal)[0]
    k = int(np.searchsorted(pre, latest, side="right")) - 1
    return int(pre[max(0, k - BACK)])


def go(key, make, source, end=None, root=None, store=None):
    """The runs make() builds, carried as far as `source`'s data reaches (to `end`'s trading day when given) - continued from the kept
    copies when they still hold, and kept again at the new moment. A source with no latest moment (a tape) is run whole, never kept."""
    cal = XT.Calendar.xnys()
    latest = source.latest()
    if latest is None:
        runs = make()
        for r in runs:
            r.go(source, end)
        return runs
    seq = cs.fix_seq(store)                                    # noted before anything is read: a fix logged while it runs is after it
    at = keep_moment(cal, latest)
    entry = load(key, root)
    runs = None
    if entry is not None and entry["keep_at"] <= latest and holds(entry, cal, store):
        import simulate as S
        runs = [S.Run.loads(b) for b in entry["runs"]]
    if runs is None:
        runs = make()
    kept = [r.go(source, end, keep_at=at) for r in runs]
    if kept and all(k is not None for k in kept) and all(r.halted is None for r in runs):
        files = set(source.files()) | (set(entry["files"]) if entry is not None and runs is not None else set())
        put(key, {"key": key, "code": CODE, "seq": seq, "keep_at": at, "files": files, "runs": kept, "made": time.time()}, root)
    return runs


def _selftest():
    import random
    import tempfile
    import simulate as S
    import timeline as TL
    import swing_strategy as SS
    import execution as E
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = XT.Calendar.xnys()
    rng = random.Random(7)
    DAY = XT.size_named(1, "day")
    k0 = cal.index("2024-01-02")
    days, px = [], 100.0
    for d in cal.dates[k0:k0 + 300]:
        o = px * (1 + rng.gauss(0, 0.006))
        c = o * (1 + rng.gauss(0, 0.018))
        days.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, 0.006))), "l": min(o, c) * (1 - abs(rng.gauss(0, 0.006))), "c": c, "v": 1000})
        px = c
    src = TL.TapeSource({"T": [(DAY, days)]})
    ex = E.Execution("next_open", "next_open")
    make = lambda: [S.Run(SS.Swing("T", "swturnclwig20", [2], 1, ex, DAY), ["T"], cal)]
    key = lambda r: [(f["t"], f["side"], round(f["price"], 9), f["qty"]) for f in r.books["T"].fills]
    end_of = lambda d: XT.stretch(cal, d, d)[1]
    full = make()[0]
    full.go(src)
    # a run kept at day 200 and continued over the rest is the whole run, decision for decision - in memory and through the disk
    part = make()[0]
    at = XT.stretch(cal, days[200]["date"], None)[0]
    kp = S.Run.loads(part.go(TL.Truncated(src, cal, end_of(days[250]["date"])), keep_at=at))
    via_disk = pickle.loads(pickle.dumps(kp))
    kp.go(src)
    via_disk.go(src)
    chk("A RUN KEPT AND CONTINUED IS THE WHOLE RUN: kept at its last decision before day 200 of a run that reached day 250, continued over every candle after - every fill the whole run's (%d), in memory and through the disk" % len(full.books["T"].fills),
        key(kp) == key(full) and key(via_disk) == key(full) and kp.decisions == full.decisions and len(key(full)) > 10, (len(key(kp)), len(key(full))))
    chk("...the kept copy stood at its last decision at or before the moment asked", kp is not part and part.prev > at and S.Run.copy(part) is not None)
    # through go(): a source with a latest moment is kept and continued; a fix before the kept day starts it again
    with tempfile.TemporaryDirectory() as td:
        root, store = Path(td) / "runs", Path(td) / "store"

        class Live(TL.Truncated):                                 # the data as it stood at a cut, saying its cut is its latest moment (a live source's now)
            def latest(self):
                return self._cut

            def files(self):
                return {(DAY, "T")}
        made = []

        def mk():
            made.append(1)
            return make()
        r1 = go("rig", mk, Live(src, cal, end_of(days[250]["date"])), root=root, store=store)[0]
        r2 = go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("go(): the first ask runs from the first candle and keeps it; the second continues from the kept copy - made once, its fills the whole run's",
            len(made) == 1 and key(r2) == key(full) and key(r1) == [f for f in key(full) if f[0] <= end_of(days[250]["date"])], (len(made),))
        _MEM.clear()
        r3 = go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("...after a restart (memory cleared) it continues from the disk: still made once", len(made) == 1 and key(r3) == key(full), len(made))
        cs.log_fix(DAY, "T", days[296]["date"], store)              # a correction inside the newest days: after the kept moment (BACK days before the last)
        go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix after the kept day: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "U", days[10]["date"], store)               # a correction of a file it never read
        go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix of a file it never read: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "T", days[10]["date"], store)               # Polygon corrects an old session it read
        r4 = go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("a fix of a file it read, before the kept day: it starts again from the first candle", len(made) == 2 and key(r4) == key(full), len(made))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
