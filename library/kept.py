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
                                    from the kept ones when they still hold. Returns the runs. ONE RUN PER KEY AT A TIME: an ask
                                    for a run being made waits for it, then continues from what it kept; the run reports the moment
                                    it has decided to on the asking job's progress (derivations.note), and a cancelled job stops only
                                    its own waiting - never the run, which is kept for the next ask.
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

_DAY = XT.size_named(1, "day")   # the calendar's trading day, as a size of the one cut
import fileio
import paths

BACK = 8                                         # trading days before the data's last one a run is kept at (the newest seven are asked again hourly)
_MEM = OrderedDict()                             # key -> the entry, the newest last
_MEM_MAX = 48
_DISK_BYTES = 4 * 1024 ** 3                       # what the kept runs may take on disk: beyond it the least recently written go (a run of years at 15 minutes is ~9 MB)
_LOCK = threading.Lock()
_FLIGHT = {}                                     # (folder, key) -> {"done": an Event, "at": the moment the run has decided to} - a run being made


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
    files = []
    with os.scandir(d) as it:                                  # the folder read once, each entry's stat once (a glob with two stats a file walked thousands of entries at every put)
        for e in it:
            if e.name.endswith(".pkl"):
                st = e.stat()
                files.append((st.st_mtime, st.st_size, Path(e.path)))
    files.sort(key=lambda x: x[0])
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
    kept_from = XT.parts_at(cal, entry["keep_at"])[0]                     # the trading day the run was kept at begins
    for f in cs.fixes_since(entry["seq"], store):
        if (f["size"], f["scope"]) in entry["files"] and XT.stretch(cal, f["first"], None)[0] < kept_from:
            return False
    return True


def keep_moment(cal, latest):
    """The moment a run is kept at, for data reaching `latest`: the start of the trading day BACK days before the last one it reaches."""
    start = XT.parts_at(cal, XT.latest_traded(cal, latest) - 1)[0]       # the trading day the data reaches begins
    return XT.back(cal, start, BACK, _DAY)


def go(key, make, source, end=None, root=None, store=None):
    """The runs make() builds, carried as far as `source`'s data reaches (to `end`'s trading day when given) - continued from the kept
    copies when they still hold, and kept again at the new moment. A source with no latest moment (a tape) is run whole, never kept."""
    import derivations as D
    cal = XT.Calendar.xnys()
    latest = source.latest()
    if latest is None:
        runs = make()
        for r in runs:
            r.go(source, end)
        return runs
    job, mk = D.current(), (str(_root(root)), key)
    while True:                                                # one run per key at a time: wait for the one being made, then continue from it
        with _LOCK:
            fl = _FLIGHT.get(mk)
            if fl is None:
                fl = _FLIGHT[mk] = {"done": threading.Event(), "at": None, "jobs": set()}
                if job:
                    fl["jobs"].add(job)
                break
            if job:
                fl["jobs"].add(job)                            # this ask waits on the run: the run is its job too
        try:
            while not fl["done"].wait(0.25):
                D._prog(job, 0, 1)                             # this ask's job cancelled: it stops waiting (the run goes on while another ask waits for it)
                D.note(job, 0, 1, fl["at"])
        except D.JobCancelled:
            with _LOCK:
                fl["jobs"].discard(job)
            raise
    D.bind(None)                                               # inside the run no loop's tick speaks for one ask: the waiters' set does, at each decision (told)
    try:
        return _go(key, make, source, end, root, store, cal, latest, fl, job)
    finally:
        D.bind(job)
        with _LOCK:
            _FLIGHT.pop(mk, None)
        fl["done"].set()


def _go(key, make, source, end, root, store, cal, latest, fl, job):
    import derivations as D

    def told(k, n, T):
        fl["at"] = T
        with _LOCK:
            waiting = set(fl["jobs"])
        if waiting and all(D.is_cancelled(j) for j in waiting):
            raise D.JobCancelled(job, D._CANCELLED.get(job))
        D.note(job, k, n, T)
    seq = cs.fix_seq(store)                                    # noted before anything is read: a fix logged while it runs is after it
    at = keep_moment(cal, latest)
    entry = load(key, root)
    runs = None
    if entry is not None and entry["keep_at"] <= latest and holds(entry, cal, store):
        import simulate as S
        runs = [S.Run.loads(b) for b in entry["runs"]]
    if runs is None:
        runs = make()
    try:
        kept = [r.go(source, end, keep_at=at, progress=told) for r in runs]
    except D.JobCancelled:
        stood = [r.dumps() for r in runs if r.prev is not None and r.halted is None]   # STOPPED BY ITS ASKS: kept as it stands at its last decision, so the same ask later continues from there
        if stood and len(stood) == len(runs):
            put(key, {"key": key, "code": CODE, "seq": seq, "keep_at": max(r.prev for r in runs) - 1, "files": set(source.files()), "runs": stood, "made": time.time()}, root)   # a nanosecond before the last decision's moment: inside its trading day (a decision at a candle's end sits on the day's boundary - the gate found a Saturday 00:00 in no day)
        raise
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
        # ONE RUN PER KEY AT A TIME: two asks at once make it once; a cancelled ask stops its own waiting, never the run
        import derivations as D
        made.clear()
        slow = threading.Event()

        def mk_slow():
            made.append(1)
            slow.wait(5)
            return make()
        got, errs, seen = {}, {}, {}

        def ask(name, job):
            D.bind(job)
            try:
                got[name] = go("flight", mk_slow, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
            except D.JobCancelled as ex:
                errs[name] = ex
            finally:
                seen[name] = D.get_progress(job)
                D._progdone(job)
        a = threading.Thread(target=ask, args=("first", "rigA"))
        a.start()
        time.sleep(0.3)
        b = threading.Thread(target=ask, args=("second", "rigB"))
        c = threading.Thread(target=ask, args=("cancelled", "rigC"))
        b.start()
        c.start()
        time.sleep(0.6)
        D.cancel_job("rigC")
        time.sleep(0.6)
        slow.set()
        for t_ in (a, b, c):
            t_.join(30)
        chk("two asks at once for one run: made once, both answered with the whole run's fills", len(made) == 1 and key(got.get("first")) == key(full) and key(got.get("second")) == key(full), (len(made), sorted(got)))
        chk("...an ask whose job is cancelled while it waits stops waiting (JobCancelled) - the run it waited for is made and kept all the same",
            "cancelled" in errs and "cancelled" not in got and load("flight", root) is not None, (sorted(errs), sorted(got)))
        fa = (seen.get("first") or {}).get("at")
        chk("...the run reports the moment it has decided to on its asking job's progress: the last one it made (epoch ms)",
            "first" in got and fa is not None and fa == got["first"].prev // 1_000_000, (fa, got.get("first") and got["first"].prev))
        # run is cancelled, the run stops at its next decision and is KEPT as it stands; the next ask continues from there
        import simulate as S
        made.clear(); _MEM.clear()
        orig_go = S.Run.go

        def slow_go(self, source, end=None, keep_at=None, progress=None):   # a decision every few milliseconds, so a cancel lands mid-run
            def prog(k, n, T):
                time.sleep(0.004)
                if progress is not None:
                    progress(k, n, T)
            return orig_go(self, source, end, keep_at=keep_at, progress=prog)
        S.Run.go = slow_go
        res = {}

        def ask2(name, job):
            D.bind(job)
            try:
                res[name] = go("stop", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
            except D.JobCancelled as ex:
                res[name] = ex
            finally:
                D._progdone(job)
                D.bind(None)
        d = threading.Thread(target=ask2, args=("stopped", "rigD"))
        d.start()
        time.sleep(0.4)
        D.cancel_job("rigD")
        d.join(30)
        S.Run.go = orig_go
        e1 = load("stop", root)
        chk("a run whose every ask was cancelled stops at its next decision (the ask hears JobCancelled) and is kept as it stood, short of the end",
            isinstance(res.get("stopped"), D.JobCancelled) and e1 is not None and e1["keep_at"] < end_of(days[299]["date"]) and len(made) == 1, (type(res.get("stopped")).__name__, e1 and e1["keep_at"], len(made)))
        r5 = go("stop", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("...the next ask continues from where it stood: the whole run's fills, nothing made again", key(r5) == key(full) and len(made) == 1, (len(made),))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
