"""THE KEPT RUNS (computed once, then only the new candles added): a strategy's run, started at its series' first candle,
is kept as it stood a few trading days before the data's end and continued from there when it is asked again - the engine never looks
ahead, so the run to a later moment begins with the run to an earlier one, decision for decision (simulate.Run).

Where it is kept: at its last decision before the start of the trading day BACK days before the last one its data reaches - the newest
seven are asked of Polygon again every date (ingest RECENT), so their candles still change; older ones change only when the store logs
a fix (candle_store.fix_seq / fixes_since: a session it held, or one before its newest, put again). A kept run is continued only while
no fix touched a file it read (Source.files) before the moment it was kept at, and while every series it read is, through that moment, what the
world holds now (reads_of: who a security is, what a set's line holds; 2026-11-04); otherwise it starts again. A run that stopped is never
kept. Kept in memory and on disk (paths.KEPT / "runs"), each under the fingerprint of the engine's code: a change of code never
continues a run the old code made.

  go(key, make, source, end=None)   the runs make() builds (simulate.Run each), carried as far as `source`'s data reaches - continued
                                    from the kept ones when they still hold. Returns the runs. ONE RUN PER KEY AT A TIME: an ask
                                    for a run being made waits for it, then continues from what it kept; the run reports the moment
                                    it has decided to on the asking job's progress (derivations.note), and a cancelled job stops only
                                    its own waiting - never the run, which is kept for the next ask.
  load / holds / put                an entry kept under a key ({key, code, seq, keep_at, files, ...}), whether it still holds, keeping
                                    one - what an indicator kept the same way uses (indicators._kept_values).
  one(k, path, held, make, said)    A KEPT BUILD BELONGS TO ITS KEY: the value kept at `path` made once on the machine - one process holds
                                    the key's lock beside the kept file and makes it, every other asker waits and reads the file; the
                                    making runs on its own thread and goes on while anyone wants it (an ask until its cancel, here or in
                                    another process; the making a nested build is read in), stopping at its next step when nobody does;
                                    each step's done of total is said on every waiting ask's job. begin(...) the same, started with the
                                    machine's own want and None until made; progress(k) how far.

Run: python kept.py (rigs)."""
import atexit
import collections
import contextlib
import dis
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
import pickle
import sys
import threading
import time
import zlib
import types
import weakref
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import answered
import asking
import candle_store as cs
import exchange_time as XT

_DAY = XT.size_named(1, "day")   # the calendar's trading day, as a size of the one cut
import fileio
import paths

BACK = 8                                         # trading days before the data's last one a run is kept at (the newest seven are asked again every date)
class Kept(dict):
    """A kept entry as it is held in memory: a dict a weak reference can name (_Held)."""


class _Held:
    """THE KEPT ENTRIES IN MEMORY, HELD BY WHAT READS THEM (A KEPT STAGE LIVES WHILE THE RUN MADE FROM IT IS KEPT): (folder, key) -> the
    entry, by a weak reference - an entry stays while a run memo's value made from it holds it (holding: strategy._RUNS, engine_chart's
    runs) and goes with the last of them, so what the memo holds is bounded by what the run memos hold and by no count of its own (a count
    of 48 held less than a mix's one ask, 99 stages, and every ask opened them all again). One lock around every touch (the request threads
    share it)."""

    def __init__(self):
        self._d = weakref.WeakValueDictionary()
        self._lock = threading.Lock()

    def get(self, k):
        with self._lock:
            return self._d.get(k)

    def put(self, k, entry):
        entry = entry if isinstance(entry, Kept) else Kept(entry)
        with self._lock:
            self._d[k] = entry
        return entry

    def clear(self):
        with self._lock:
            self._d.clear()

    def __len__(self):
        with self._lock:
            return len(self._d)


_MEM = _Held()                                   # (folder, key) -> the entry while a run made from it is kept (_Held)
_HOLDING = threading.local()                     # this thread's makings collecting what they read and kept (holding)


class holding:
    """THE ENTRIES A MAKING READ AND KEPT: `with KP.holding() as held:` - every entry load() returned and put() kept on this thread
    meanwhile, the newest per key, is in `held` ({(folder, key): entry}); the run memo's value holds it (strategy._make_run,
    engine_chart._runs), so the stage memo keeps those entries exactly while that run is kept. Makings nest: an outer one holds what an
    inner one read. THE WORLD'S CLOCK IS READ AS THE OUTERMOST BEGINS (world_clock), before anything it reads - its series, its tables, a
    stage's identities - and every keeping inside it asks against that reading (world_stood)."""

    def __enter__(self):
        self.held = {}
        st = getattr(_HOLDING, "stack", None)
        if st is None:
            st = _HOLDING.stack = []
            _HOLDING.memos = []
            _HOLDING.clocks = []
        st.append(self.held)
        _HOLDING.memos.append({})
        _HOLDING.clocks.append(_HOLDING.clocks[0] if _HOLDING.clocks else _clock_now())
        return self.held

    def __exit__(self, *exc):
        _HOLDING.stack.pop()
        _HOLDING.memos.pop()
        _HOLDING.clocks.pop()
        return False


def _clock_now():
    import world as W
    return W.restated()


def world_clock():
    """THE WORLD'S CLOCK OF RESTATED CELLS (world.restated) AS THIS MAKING FIRST READ IT: read as the outermost making on this thread began
    (holding), before its first read - else now, for a keeping that is a making by itself (piece, go asked outside one)."""
    cl = getattr(_HOLDING, "clocks", None)
    return cl[0] if cl else _clock_now()


def world_stood(c0):
    """ONE RULE FOR EVERY KEEPING (a piece's stages, a whole run, an indicator's machine): read after the last identity is computed and
    before anything is put - did the world restate no laid cell since the clock read `c0` (world_clock): none begun since, none under way
    then or now. Else what was made may hold cells the world no longer holds under identities of the cells it holds: kept nothing (the run
    still answers its ask). A laying that only adds candles never moves the clock. KEEPING NOTHING IS SEEN: counted as a why beside the
    stages that fell (tally's "stages fell", FELL), so a mark left open shows in the making's line at its first run, never only as slowness."""
    if not c0[1] and _clock_now() == c0:
        return True
    why = NOTHING_KEPT
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        t_["stages fell"][why] = t_["stages fell"].get(why, 0) + 1
    FELL[0] += 1
    return False


def making_memo():
    """THIS THREAD'S MAKING'S OWN READS (holding): a dict that lives as long as the making - what one making reads twice (a name's seen, for
    the stage it continues from and the series it reads) it reads once - or None outside a making."""
    ms = getattr(_HOLDING, "memos", None)
    return ms[-1] if ms else None


def _hold(mk, entry):
    """`entry` read or kept under `mk` on this thread: every making collecting here holds it (holding)."""
    for h in getattr(_HOLDING, "stack", None) or ():
        h[mk] = entry
    return entry
_LOCK = threading.Lock()
_FLIGHT = {}                                     # (folder, key) -> {"done": an Event, "at": the moment the run has decided to} - a run being made
_TALLY = threading.local()                       # this thread's count of the pieces it continued from their kept stages and made anew (tally)
MADE = [0]                                       # how many runs this process has had to make from their first candle: what a reply says, so a landing's proof can tell a run read from a run made
FELL = [0]                                       # how many kept stages this process found moved by what they read (piece): what a reply says beside MADE, so a stage that falls at every ask is seen
_STAMP = {}                                      # a kept file -> its modification as this process last read or wrote it: under the key's lock a file another process wrote since is read again (_newest)


# ---------------------------------------------------------------- ONE CODE IDENTITY PER DERIVATION (2026-11-04) ------------------------
HERE = Path(__file__).resolve().parent
_OURS = {}                                       # a module's name -> whether it is the library's (_ours)
NOT_THE_CODE = {"lines", "world", "candles", "candle_store", "candles_archive", "dataset_query", "dataset_meta", "derivations", "kept", "ingest", "identity", "reference", "polygon_fetch", "tables", "paths", "fileio", "env", "memo", "procs", "asking"}   # THE DATA'S OWN LAYERS: what they answer is what a derivation read (world.cells_id, the membership), so a change to how they answer moves that, not this
ENGINE = ("simulate", "execution", "matcher", "timeline", "rule_strategy", "candle_strategy", "basket_strategy", "signal_strategy")   # what a kept run's code is followed from


def _ours(name):
    """Is this module a file of the library? Each name asked for itself, once a process: a file no one names is none of a derivation's code."""
    if name not in _OURS:
        _OURS[name] = (HERE / (name + ".py")).is_file()
    return _OURS[name]


def _plain(v):
    """A value's canonical words when it is plain data - the same in every process whatever its hash seed - else None."""
    if v is None or isinstance(v, (bool, int, float, str, bytes)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        got = [_plain(x) for x in v]
        return None if None in got else type(v).__name__ + "(" + ",".join(got) + ")"
    if isinstance(v, (set, frozenset)):
        got = [_plain(x) for x in v]
        return None if None in got else "set(" + ",".join(sorted(got)) + ")"
    if isinstance(v, dict):
        got = [(_plain(k), _plain(x)) for k, x in v.items()]
        return None if any(a is None or b is None for a, b in got) else "dict(" + ",".join(a + ":" + b for a, b in got) + ")"
    return None


def _code_words(c, top=True):
    """A code object as words: what it runs, never where it stands. No line numbers; no docstring (a function's first constant); a nested class body's line number blanked."""
    out = [c.co_code.hex(), repr(c.co_names), repr(c.co_varnames), repr(c.co_freevars), repr(c.co_cellvars), str(c.co_argcount), str(c.co_kwonlyargcount), str(c.co_flags)]
    for i, k in enumerate(c.co_consts):
        if isinstance(k, types.CodeType):
            out.append(_code_words(k, False))
        elif i == 0 and isinstance(k, str) and c.co_flags & inspect.CO_OPTIMIZED:
            out.append("doc")
        elif "__firstlineno__" in c.co_names and k == c.co_firstlineno:
            out.append("line")
        else:
            out.append(_plain(k) or repr(type(k)))
    return "|".join(out)


def _constant(name, v):
    """A module's value by name when it is a constant of the code: an upper-case name holding plain data; a list, a dict or a set only under a public one (a private one is a process's memory - a memo, a marker - and differs from process to process). None otherwise."""
    if not name.isupper() or (name.startswith("_") and isinstance(v, (list, dict, set))):
        return None
    return _plain(v)


def _names_in(c):
    names = set(c.co_names)
    for k in c.co_consts:
        if isinstance(k, types.CodeType):
            names |= _names_in(k)
    return names


def _members(cls):
    """A class's own functions, and its own plain attributes by name."""
    fns, plain = [], []
    for k, v in vars(cls).items():
        fn = v.__func__ if isinstance(v, (staticmethod, classmethod)) else (v.fget if isinstance(v, property) else v)
        if inspect.isfunction(fn):
            fns.append(fn)
        elif not k.startswith("__") and _plain(v) is not None:
            plain.append(k + "=" + _plain(v))
    return fns, sorted(plain)


def _defined_in(mod):
    """A module's own functions and classes; its rigs are no part of what a derivation runs."""
    return [v for v in vars(mod).values() if (inspect.isfunction(v) or inspect.isclass(v)) and v.__module__ == mod.__name__ and "selftest" not in v.__name__ and not v.__name__.endswith("_rig")]


def _imported_by(c):
    """The modules a code object imports where it runs (a function's own `import x`), by its import instructions."""
    out = {i.argval.split(".")[0] for i in dis.get_instructions(c) if i.opname == "IMPORT_NAME"}
    for k in c.co_consts:
        if isinstance(k, types.CodeType):
            out |= _imported_by(k)
    return out


def code_id(*things, follow=False, also=()):
    """THE CODE IDENTITY OF A DERIVATION (2026-11-04, the same fact as a cube's builder): the loaded code objects of the functions that make it, and the plain constants they read, hashed: functions, classes or whole modules named.
    A comment, a docstring, a moved line and another module's landing change nothing; a change to what runs changes it, so exactly the derivations it could change are made again. Hashed from what this process loaded, never the
    file, so a pull under a running process moves nothing it keys by. With `follow`: and every function the named ones can reach, from the names in their code - a global by what it is, an attribute whose receiver the code cannot say by every
    function or method of that name in the modules reached - to a fixed point, so it depends on the roots and the code alone, never on what a process happens to have imported. The data's own layers (NOT_THE_CODE) are not followed:
    what they answer is what the derivation read, and is keyed by that. `also`: data layers that ARE the code of this derivation (a membership is made by the world's and the dataset's own functions).
    MADE ONCE PER PROCESS (the code a process loaded is one version for its whole life): the first asker of the same roots walks, every
    other asker - at once or later, on any thread - waits for that walk and reads it; a walk is never made twice beside itself."""
    key = (things, follow, tuple(also))
    with _IDS_LOCK:
        one = _IDS.get(key)
        if one is None:
            one = _IDS[key] = {"lock": threading.Lock()}
    if "id" not in one:
        with one["lock"]:
            if "id" not in one:
                one["id"] = _made(things, follow, also)
    return one["id"]


_IDS_LOCK = threading.Lock()
_IDS = {}                                                                # (roots, follow, also) -> {"lock", "id"}: this process's code identities, each walked once (code_id)
WALKS = [0]                                                              # how many walks this process has made: what the rig counts


def _made(things, follow, also):
    """One walk of the roots and its hash: what code_id makes once per process, and what a rig reads afresh to see the identity holds no process's memory."""
    WALKS[0] += 1
    return _hashed(*_walk(things, follow, also))


def _hashed(funcs, classes, more=()):
    h = hashlib.sha256()                                                 # by qualified name alone, its module's name no part of what runs (a file run as a script is __main__)
    for k, words in sorted((k.split(".", 1)[1], w) for k, v in list(funcs.items()) + list(classes.items()) for w in v):
        h.update(("%s\n%s\n" % (k, words)).encode("utf-8", "replace"))
    for words in more:
        h.update((words + "\n").encode("utf-8", "replace"))
    return h.hexdigest()[:32]


def built_id(built, *things):
    """THE CODE OF A THING AS IT WAS BUILT (2026-11-05, a line's table: any change in the machines' module made every line's table again, 11 of the last 60 landings): the classes found in the built object, walking what it holds, the functions it
    holds, the plain numbers it was built with, and what those classes reach by direct reference. How the builder chose them is no part of it: a builder that builds another thing moves this by the thing it built. `things`: what runs it besides."""
    roots, plain, seen = list(things), [], set()
    todo = [("", built)]
    while todo:
        at, o = todo.pop()
        if id(o) in seen:
            continue
        seen.add(id(o))
        words = _plain(o)
        if words is not None:
            plain.append(at + "=" + words)
        elif isinstance(o, (list, tuple)):
            todo += [("%s[%d]" % (at, i), x) for i, x in enumerate(o)]
        elif isinstance(o, dict):
            todo += [("%s[%r]" % (at, k), x) for k, x in o.items()]
        elif inspect.isfunction(o):
            roots.append(o)
        elif _ours(type(o).__module__):
            roots.append(type(o))
            todo += [(at + "." + k, x) for k, x in vars(o).items()]
    return _hashed(*_walk(roots, True, by_name_too=False), sorted(plain))


def _walk(things, follow, also=(), by_name_too=True):
    """code_id's walk: {function's name: its words}, {class's name: its words}. `by_name_too` False: only what the code refers to directly, never every function sharing an attribute's name."""
    funcs, classes, seen, names, by_name, joined = {}, {}, set(), set(), {}, set()
    todo = []
    not_code = NOT_THE_CODE - set(also)

    def join(mod):
        if mod.__name__ in joined or mod.__name__ in not_code or not _ours(mod.__name__):
            return
        joined.add(mod.__name__)
        for v in _defined_in(mod):
            by_name.setdefault(v.__name__, []).append(v)
            if v.__name__ in names:
                todo.append(v)
            if inspect.isclass(v):
                for fn in _members(v)[0]:
                    by_name.setdefault(fn.__name__, []).append(fn)
                    if fn.__name__ in names:
                        todo.append(fn)

    for t in things:
        if isinstance(t, types.ModuleType):
            todo += _defined_in(t)
            if follow:
                join(t)
        else:
            todo.append(t)
    while todo:
        o = todo.pop()
        if id(o) in seen:
            continue
        seen.add(id(o))
        if inspect.isclass(o):
            fns, plain = _members(o)
            classes.setdefault("%s.%s" % (o.__module__, o.__qualname__), []).append(",".join(plain) + "|" + ",".join(b.__name__ for b in o.__bases__))
            todo += fns
            if follow:
                todo += [b for b in o.__bases__ if _ours(b.__module__) and b.__module__ not in not_code]
            continue
        if not inspect.isfunction(o):
            continue
        here = o.__globals__
        used = _names_in(o.__code__)
        plain = sorted(k + "=" + _constant(k, here[k]) for k in used if k in here and _constant(k, here[k]) is not None)
        funcs.setdefault("%s.%s" % (o.__module__, o.__qualname__), []).append(_code_words(o.__code__) + "|" + (_plain(o.__defaults__) or "") + "|" + (_plain(o.__kwdefaults__) or "") + "|" + ",".join(plain))   # a list: a dataclass's generated methods share one name
        for cell in o.__closure__ or ():
            try:
                held = cell.cell_contents
            except ValueError:
                continue
            if inspect.isfunction(held) or (follow and inspect.isclass(held)):
                todo.append(held)
        if not follow:
            continue
        for k in (used - names) if by_name_too else ():
            names.add(k)
            todo += by_name.get(k, [])
        for k in _imported_by(o.__code__) if by_name_too else ():
            if _ours(k) and k not in not_code:                           # a module this function imports where it runs
                try:
                    join(importlib.import_module(k))
                except Exception:                                        # a module that cannot be loaded here runs nothing here
                    pass
        for k in used:
            g = here.get(k)
            if inspect.ismodule(g):
                join(g)
            elif (inspect.isfunction(g) or inspect.isclass(g)) and _ours(g.__module__) and g.__module__ not in not_code:
                todo.append(g)
            elif isinstance(g, dict):
                todo += [v for v in g.values() if inspect.isfunction(v) or inspect.isclass(v)]
            elif isinstance(g, (list, tuple)):
                todo += [v for v in g if inspect.isfunction(v) or inspect.isclass(v)]
    return funcs, classes


def run_code():
    """A kept run's code identity: the engine and every strategy, through the functions they can reach. What a piece of a run carries beside the cells it read (world.cells_id) and the membership."""
    return code_id(*[importlib.import_module(m) for m in ENGINE], follow=True)


def _root(root=None):
    return Path(root) if root is not None else paths.kept_dir("runs")   # the instance's kept runs (paths.KEPT, 2026-10-31)


KEPT_AS = "kept only while the world restated no laid cell (2026-12-16)"   # A NEW NAME FOR EVERY KEPT FILE: one kept before it may hold cells the world no longer holds, and nothing tells which - never read


def _path(key, root=None):
    return _root(root) / (hashlib.sha1(repr((run_code(), KEPT_AS, key)).encode("utf-8")).hexdigest() + ".pkl")


def _from_disk(key, root=None):
    """The entry kept under `key` as its file holds it, whole, or None (none, another code's, or kept before it said what it read)."""
    path = _path(key, root)
    try:
        stamp = os.stat(path).st_mtime_ns
        entry = pickle.loads(zlib.decompress(fileio.read_bytes(path)))
    except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError, zlib.error):
        return None
    _STAMP[str(path)] = stamp
    if entry.get("code") != run_code() or entry.get("key") != key:
        return None
    if "stages" not in entry and "reads" not in entry:         # kept before an entry said what it read (2026-11-04): nothing to hold it by, so no entry
        return None
    return entry


def load(key, root=None):
    """The entry kept under `key`: as memory holds it while a run made from it is kept (holding) - every stage of it, so continuing and
    keeping it again read nothing back - else from its file, read once, memory then holding it."""
    mk = (str(_root(root)), key)                               # the folder it is kept in: a rig's data never answers for the real data
    hit = _MEM.get(mk)
    if hit is not None:
        return _hold(mk, hit)
    entry = _from_disk(key, root)
    if entry is not None:
        _hold(mk, _MEM.put(mk, entry))
    return entry


def _newest(key, root=None):
    """THE ENTRY UNDER `key` AS THE MACHINE HOLDS IT, read with the key's lock in hand (piece): memory's, unless its file was written by
    another process since this one last read or wrote it (the lock is let go only once the file is written: _Writer), then the file's."""
    mk = (str(_root(root)), key)
    hit = _MEM.get(mk)
    path = _path(key, root)
    try:
        now = os.stat(path).st_mtime_ns
    except OSError:
        now = None
    if hit is not None and (now is None or _STAMP.get(str(path)) == now):
        return _hold(mk, hit)
    entry = _from_disk(key, root)
    if entry is None:
        return _hold(mk, hit) if hit is not None else None
    return _hold(mk, _MEM.put(mk, entry))


def put(key, entry, root=None, lock=None):
    """AN ENTRY KEPT: memory holds it at once, and its file is written after the reply (_WRITER) - an ask never waits on a file. `lock`: the
    key's lock on the machine (kept.one's), let go by the writer once that file is written."""
    mk = (str(_root(root)), key)
    entry = _hold(mk, _MEM.put(mk, entry))
    _WRITER.put(_path(key, root), entry, lock)
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:                                         # what a stop during this making could lose: the most files waiting for the writer
        t_["files waiting at most"] = max(t_["files waiting at most"], _WRITER.pending())


class _Writer:
    """THE KEPT FILES ARE WRITTEN AFTER THE REPLY (the laying's profile: a keep read its file back and wrote it whole on the
    ask, two thirds of a piece's make): one thread per process takes each entry kept, the newest per file, and writes it - compressed to a
    file of its own, then put in place of the old one whole; it removes nothing (the machine's keeper does, when the disk needs room: keeper.py). AT ANY STOP every file is whole, the earlier or
    the later; what was kept and not yet written is made again on its next ask (a server ends by os._exit or is terminated: nothing runs
    after it). A process that ends by returning finishes the write in flight and writes what waits (drain). `hold`: while clear, nothing is
    taken to be written."""

    def __init__(self):
        self._order = collections.deque()                       # the files waiting, in the order they were first kept
        self._want = {}                                         # each one's newest entry
        self._cv = threading.Condition()
        self.hold = threading.Event()
        self.hold.set()
        self._thread = None
        self._busy = False
        self._locks = {}                                        # a file -> the keys' locks on the machine let go once it is written (put's lock)

    def put(self, path, entry, lock=None):
        with self._cv:
            if path not in self._want:
                self._order.append(path)
            self._want[path] = entry
            if lock is not None:
                self._locks.setdefault(path, []).append(lock)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="kept-writer", daemon=True)
                self._thread.start()
            self._cv.notify()

    def pending(self):
        with self._cv:
            return len(self._order) + (1 if self._busy else 0)

    def drain(self):
        """A PROCESS ENDING BY RETURNING WRITES WHAT IT KEPT (at exit): the writer takes nothing more, its write in flight is finished, then
        every entry still waiting is written on the calling thread."""
        self.hold.clear()
        with self._cv:
            while self._busy:
                self._cv.wait(0.05)
        while True:
            with self._cv:
                if not self._order:
                    return
                path = self._order.popleft()
                entry = self._want.pop(path)
                locks = self._locks.pop(path, [])
            _written(path, entry, locks)

    def flush(self):
        """Every entry kept so far written (a rig standing for a process started fresh)."""
        with self._cv:
            while self._order or self._busy:
                self._cv.wait(0.05)

    def _run(self):
        while True:
            self.hold.wait()
            with self._cv:
                if not self._order:
                    self._cv.wait()
                    continue                                    # woken: held again, or something to write - asked from the top
                path = self._order.popleft()
                entry = self._want.pop(path)
                locks = self._locks.pop(path, [])
                self._busy = True
            try:
                _written(path, entry, locks)
            finally:
                path = entry = locks = None                             # the writer holds no entry once written: memory keeps it only while a run made from it is kept
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()


def _written(path, entry, locks):
    """An entry written to its file, its modification noted as this process's own (_newest), then the keys' locks handed with it let go -
    written or not (a file not written: the entry is made again when next asked, the earlier file whole)."""
    try:
        _write(path, entry)
        _STAMP[str(path)] = os.stat(path).st_mtime_ns
    except OSError as e:
        print("kept: %s not written: %s" % (path.name, e), flush=True)
    finally:
        for lk in locks:
            lk.__exit__(None, None, None)


def _write(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = fileio.tmp_of(path)
    tmp.write_bytes(zlib.compress(pickle.dumps(dict(entry), protocol=pickle.HIGHEST_PROTOCOL), 1))   # a piece's stages repeat its fills: 4 to 1, 3 ms
    fileio.replace(tmp, path)


_WRITER = _Writer()
atexit.register(_WRITER.drain)


def _rewritten_before(files, seq, at, store=None):
    """THE STORE'S CLOCK FOR WHAT IT ANSWERED: did it rewrite one of `files` since its `seq`-th fix, at a session begun before the moment
    `at` (candle_store.fixes_touching - the log speaks in trading days, read here through the calendar's one door)."""
    cal = XT.Calendar.xnys()
    return any(XT.stretch(cal, f["first"], None)[0] < at for f in cs.fixes_touching(files, seq, store))


def holds(entry, cal, store=None):
    """Does a kept entry still hold: no fix logged since it was made touched a file it read, at a session begun before the moment it stands at."""
    return not _rewritten_before(entry["files"], entry["seq"], entry["keep_at"], store)


def reads_of(read, source, upto):
    """WHAT A RUN READ BEFORE THE MOMENT upto (2026-11-04, the rehearsal of the identity fix: a saved rule over the S&P kept its trades on the old set, its own column beside them on the new):
    {(name, size): what was read of it (line_id, the one fact a kept stage's lines are too)}, derived on each ask and never stamped. `read`: the series it read through the door
    (simulate.Run.reading). A fact it read moved before upto, the ids differ and the run starts again; moved after, it reads the new fact from there as any run does."""
    return {(n, z): line_id(source, n, z, upto) for n, z in read}


def keep_moment(cal, latest):
    """The moment a run is kept at, for data reaching `latest`: the start of the trading day BACK days before the last one it reaches."""
    start = XT.parts_at(cal, XT.latest_traded(cal, latest) - 1)[0]       # the trading day the data reaches begins
    return XT.back(cal, start, BACK, _DAY)


def stage_moments(first, reach):
    """WHERE A PIECE IS KEPT, BETWEEN ITS FIRST CANDLE AND THE LAID CELLS' END: the end, and back from it at distances that halve toward it - so a cell moved near the end, which the newest candles do, re-steps a few candles, one long ago a share of the history, and no count of days stands anywhere. (Two moments in a nanosecond of each other are one.)
    ONE SET, FIXED BY THE LAID END WHATEVER AN ASK'S END: an ask cut before the laid end (a chart's view panned back) is kept at those of these moments it reaches and leaves the later ones as they stand (piece) - a cut never places a set of its own."""
    first, reach = int(first), int(reach)
    out, gap = {reach}, reach - first
    while gap > 1:
        gap //= 2
        out.add(reach - gap)
    return sorted(out)


def thinned(stages):
    """The stages kept as a piece moves on: the newest, and going back only a stage at least twice as far from the newest as the one kept after it - the same halving, whatever the moves. Measured by the moment
    of the one set each stands for ("for": stage_moments' own halving, so a set's stages are all kept; by the decision each stands at, a gap over a closed day dropped one of the set and the next ask made it again)."""
    if not stages:
        return []
    newest = stages[-1]["for"]
    out, age = [stages[-1]], 0
    for st in reversed(stages[:-1]):
        a = newest - st["for"]
        if a >= 2 * age:
            out.append(st)
            age = a
    return out[::-1]


def tally():
    """THE PIECES A MAKING CONTINUED AND MADE ANEW, THE DECISIONS THEY STEPPED, THE MOST KEPT FILES WAITING FOR THE WRITER, THE SERIES
    IT READ BUILT OR BUILT ITSELF, AND THE KEPT STAGES IT PASSED OVER WITH WHY, on this thread: {continued, made, decisions stepped, files
    waiting at most, series read, series built, stages fell: {why: n}}, counted from zero at this call - what a making says of itself in the
    log (strategy._make_run; the series: timeline._Series; the whys: piece)."""
    t = {"continued": 0, "made": 0, "decisions stepped": 0, "files waiting at most": 0, "series read": 0, "series built": 0, "stages fell": {}}
    _TALLY.t = t
    return t


def counted(what):
    """One more of `what` in this thread's tally (tally), when a making is counting."""
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        t_[what] += 1


def hold(mk, obj):
    """`obj`, which memory keeps by a weak reference under `mk`, held by every making collecting on this thread (holding) - so it lives
    while a run made from it is kept."""
    return _hold(mk, obj)


class Unkept(RuntimeError):
    """A READ NO IDENTITY HOLDS: the run read a derivation by its own key (answered.kept) - no stage's identity sees it move, so it is never kept silently."""


def line_id(source, n, z, at):
    """WHAT A RUN READ OF THE SERIES `n` AT `z` BEFORE THE MOMENT `at`: its records' own answers (candles.Record.reads), each asked of the
    one cut a build to `at` reads (timeline.Cut), in the order the source serves them - the records the making reads (timeline.lines_of),
    never made again. Each record answers from where its candles are born (a rank's or a breadth's from its table's row, a group's line by
    its maker, a security's by who it is - its candles held by the store's own clock); this digests nothing. A record moved after the cut,
    or a new one, moves nothing; one moved before it moves it. The same in every process. A name the source no longer serves raises its
    NoData. ONE FACT FOR EVERY READER: a kept stage's lines (_lines_of) and a kept run's reads (reads_of)."""
    import candles as C
    import timeline as TL
    cal = XT.Calendar.xnys()
    src = TL.lines_of(source)
    cut = TL.Cut(src, n, z, cal, at)
    return "+".join(str(r.reads(cut)) for r in src.records(n) if C.serves(r, z, cal))


def _lines_of(asked, source, at):
    """{(name, size): line_id} of every line in `asked` at the moment `at`."""
    return {k_: line_id(source, k_[0], k_[1], at) for k_ in sorted(asked, key=repr)}


def _why_fell(st, read_id, source, store):
    """Why a kept stage no longer stands - what it read moved before its moment - or None: the rule's reads (read_id), the world's digests
    of the cells it was answered, the store's files it was answered from, a line it read (named)."""
    import timeline as TL
    at = st["at"]
    if st["read"] != read_id(at):
        return "the rule's reads"
    if _world_ids(st["world"], at) != st["world"]:
        return "the world's digests"
    if _rewritten_before(st["files"], st["seq"], at, store):
        return "the store's files"
    for (n_, z_), id_ in sorted(st["lines"].items(), key=repr):
        try:
            if line_id(source, n_, z_, at) != id_:
                return "a line " + str(n_)
        except TL.NoData:
            return "a line " + str(n_)
    return None


def _standing(entry, stop, read_id, source, store):
    """THE NEWEST STAGE OF `entry` AN ASK REACHING THE MOMENT `stop` CONTINUES FROM: (its index or -1, {why: n} of every stage passed over) -
    one past `stop` is left as it stands, unchecked (past this ask's end); one at or before it is checked, newest first."""
    stages = (entry or {}).get("stages") or []
    fell = {}
    if not stages:
        fell["none kept"] = 1
    for i in range(len(stages) - 1, -1, -1):
        why = "past this ask's end" if stages[i]["at"] > stop else _why_fell(stages[i], read_id, source, store)
        if why is None:
            return i, fell
        fell[why] = fell.get(why, 0) + 1
    return -1, fell


def _wanted(entry, i, moments, stop):
    """The stage moments an ask reaching `stop` has to keep: those at or before it that no standing stage stands for yet."""
    since = entry["stages"][i]["for"] if i >= 0 else None
    return [t for t in moments if t <= stop and (since is None or t > since)]


def piece(key, make, source, first, reach, read_id, end=None, root=None, store=None):
    """A PIECE OF A LARGER RUN (2026-11-04, A RUN IS MADE IN PIECES): the run make() builds, carried as far as `source`'s data reaches (to `end`), from the newest stage kept that still stands: each stage holds the run at
    its last decision at or before a moment of the ONE SET (stage_moments(first, reach): `reach` the laid cells' end, so nothing a stage read lies past what they cover) and what it read before that decision. AN ASK'S
    END PLACES NO STAGE: an ask reaching `stop` (its data's latest moment, or `end` when sooner) keeps the moments of the set at or before stop that no stage stands for yet, and leaves every stage past stop as it stands,
    unchecked until an ask reaches it - a chart panned back and forth steps only its tail. A moved read leaves the stages before it standing and re-steps from the nearest; the tail past `reach` is stepped each time,
    never kept. A STAGE IS KEYED BY EVERY READ ITS RUN MADE before its moment, as the answerers wrote them (answered.py): the rule's own reads (read_id(t)), the world's answers by the world's digest of those cells
    (world.held_id), the store's by the store's own clock for exactly their files (`files`, `seq`: candle_store.fixes_touching), and a line kept in memory - a member's line, a set's rank, a tape - by what was read of
    it (line_id, recomputed from the asking source). A derivation read by its own key (a kept run: answered.kept) is held by no identity: refused (Unkept). A STAGE PASSED OVER IS COUNTED WITH ITS WHY (tally's "stages
    fell", FELL): one that falls at every ask is seen, never only slow. ONE MAKING PER KEY: an ask with stages to keep makes them through kept.one (one making per key in this process, one on the machine under the key's
    lock beside its file, every asker's cancel its own), reads the entry again with the lock in hand (_newest) and hands the lock to the writer, which lets it go once the file is written; an ask with nothing to keep
    takes no lock. -> the run."""
    import derivations as D
    clock = world_clock()                                      # before the first read: the stages' identities asked below, the stage loaded
    stop = source.latest() if end is None else min(source.latest(), int(end))
    moments = stage_moments(first, int(reach))
    entry = load(key, root)
    i, fell = _standing(entry, stop, read_id, source, store)
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        for why, n_ in fell.items():
            t_["stages fell"][why] = t_["stages fell"].get(why, 0) + n_
    FELL[0] += sum(n_ for why, n_ in fell.items() if why not in ("past this ask's end", "none kept"))
    if not _wanted(entry, i, moments, stop):                  # NOTHING TO KEEP: the tail stepped, no lock taken
        return _step(key, make, source, end, stop, root, store, entry, i, [], read_id, lambda k, n, T: D.check(), clock)
    me = object()
    on_hold = (list(getattr(_HOLDING, "stack", None) or ()), list(getattr(_HOLDING, "memos", None) or ()), list(getattr(_HOLDING, "clocks", None) or ()))

    def making(step):
        """The stages kept under the key's lock, on the making's own thread: the asking making's holding, its reads and its count are its."""
        _HOLDING.stack, _HOLDING.memos, _HOLDING.clocks = on_hold
        _TALLY.t = t_
        try:
            got = _newest(key, root)
            j = _standing(got, stop, read_id, source, store)[0]
            return me, _step(key, make, source, end, stop, root, store, got, j, _wanted(got, j, moments, stop), read_id, lambda k, n, T: step(k, n), clock, keep=True)
        finally:
            _HOLDING.stack = _HOLDING.memos = _HOLDING.clocks = _TALLY.t = None
    by, run = one(("piece",) + (str(_root(root)), key), _path(key, root), lambda: None, making, "a run's kept stages")
    if by is me:
        return run
    entry = load(key, root)                                    # another ask's making kept them: this ask continues from them, keeping nothing
    i = _standing(entry, stop, read_id, source, store)[0]
    return _step(key, make, source, end, stop, root, store, entry, i, [], read_id, lambda k, n, T: D.check(), clock)


def _step(key, make, source, end, stop, root, store, entry, i, want, read_id, progress, clock, keep=False):
    """THE RUN CONTINUED FROM stage i of `entry` (or made from its first candle) and carried as far as `source`'s data reaches, keeping a
    stage for each moment of `want` (keep: put, the key's lock handed to the writer) - and when the making ends unwanted, every stage crossed
    before it is put all the same: each is a whole fact the moment it is crossed, good for every later ask. A wanted moment's stage is the run at its last
    decision at or before it; a stage reached again with no decision since stands for the later moment too ("for"). The stages past the
    ask's end `stop` stay as they stand; those at or before it after stage i (they fell) go. Kept only while the world restated nothing
    since `clock` (world_stood), asked once the last stage's identities are read."""
    import simulate as S
    seq = cs.fix_seq(store)                                    # the store's clock before anything is read: a fix logged while the run reads is after it
    stages = (entry or {}).get("stages") or []
    held = stages[:i + 1] if i >= 0 else []
    if held:
        run = S.Run.loads(held[-1]["run"])
    else:
        MADE[0] += 1
        run = make()
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        t_["continued" if held else "made"] += 1
    before = run.decisions
    got, at_T, unwanted = [], [None], None

    def told(k, n, T):
        progress(k, n, T)
        at_T[0] = T                                            # the run goes on to T: a stage crossed now stands for the moments before T

    def crossed(m_, b_):                                       # the run at its decision m_, crossed: it stands for the wanted moments from m_ to the next decision
        got.append((m_, b_, None if at_T[0] is None or m_ >= at_T[0] else at_T[0]))
    with answered.recording() as rec:
        try:
            run.go(source, end, progress=told, stages=(want, crossed))
        except Unwanted as e:                                  # EVERY ASKER CANCELLED: the stepping ahead is pointless, the stages crossed are not - kept, then the making ends
            if not keep:
                raise
            unwanted = e
    if t_ is not None:
        t_["decisions stepped"] += run.decisions - before
    if not keep or run.halted is not None or not got:        # a run that stopped is never kept
        if unwanted is not None:
            raise unwanted
        return run
    world_, store_, line_, kept_ = rec.snapshot()
    if kept_:
        raise Unkept("%s read derivations by their own keys, which no stage's identity holds: %s" % (key, sorted(str(k_)[:80] for k_ in kept_)[:3]))
    last = held[-1] if held else None
    inherited = set(last["files"]) if last else set()
    asked_w = set(world_) | (set(last["world"]) if last else set())
    asked_l = set(last["lines"]) if last else set()
    stands_for = {}
    for t in want:                                             # each wanted moment's stage: the run at its last decision at or before it, crossed before the next
        for m_, _b, bound in got:
            if m_ <= t and (bound is None or t < bound):
                stands_for[m_] = max(stands_for.get(m_, t), t)
    fresh = []
    for m_, b_, _bound in got:
        if m_ not in stands_for:
            continue
        if last is not None and m_ <= last["at"]:
            if m_ == last["at"] and stands_for[m_] > last["for"]:   # no decision since the stage continued from: it stands for the later moment too
                last = dict(last, **{"for": int(stands_for[m_])})
                held = held[:-1] + [last]
                fresh.append(None)
            continue
        files = inherited | {f for (_n, _z), (t0_, _t1, fs) in store_.items() if t0_ < m_ for f in fs}
        lines_ = asked_l | {k_ for k_, (t0_, _t1) in line_.items() if t0_ < m_}
        fresh.append({"at": int(m_), "for": int(stands_for[m_]), "run": b_, "read": read_id(m_), "world": _world_ids(asked_w, m_), "lines": _lines_of(lines_, source, m_),
                      "files": frozenset(files), "seq": seq})
    if fresh and world_stood(clock):
        later = [st for st in stages if st["at"] > stop]
        kept_now = sorted(held + [f for f in fresh if f is not None] + later, key=lambda st: st["for"])
        put(key, {"key": key, "code": run_code(), "stages": thinned(kept_now), "made": time.time()}, root, _IN.making.hand_lock() if getattr(_IN, "making", None) is not None else None)
    if unwanted is not None:
        raise unwanted
    return run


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
        t_wait = time.perf_counter()
        try:
            while not fl["done"].wait(0.25):
                D._prog(job, 0, 1)                             # this ask's job cancelled: it stops waiting (the run goes on while another ask waits for it)
                D.note(job, 0, 1, fl["at"])
        except D.JobCancelled:
            with _LOCK:
                fl["jobs"].discard(job)
            raise
        finally:
            D.waited(D.RUN_ELSEWHERE, time.perf_counter() - t_wait)   # A WAIT ON ANOTHER'S MAKING IS NAMED: in the ask's line, never its unexplained rest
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

    doors = []                                                 # the door each run goes with: what it read through it stays there after the run has let it go

    def told(k, n, T):
        fl["at"] = T
        for r_ in runs:
            if r_._door is not None and not any(d_ is r_._door for d_ in doors):
                doors.append(r_._door)
        with _LOCK:
            waiting = set(fl["jobs"])
        if waiting and all(D.is_cancelled(j) for j in waiting):   # EVERY ask that wanted this run has been cancelled: it stops at this decision, kept as it stands
            raise D.JobCancelled(job, D._CANCELLED.get(job))
        D.note(job, k, n, T)
    seq = cs.fix_seq(store)                                    # noted before anything is read: a fix logged while it runs is after it
    clock = world_clock()                                      # the world's, before anything is read (world_stood)
    at = keep_moment(cal, latest)
    entry = load(key, root)
    runs = None
    if entry is not None and entry["keep_at"] <= latest and answers_hold(entry, cal, store) and reads_of(entry["read"], source, entry["keep_at"]) == entry["reads"]:
        import simulate as S
        runs = [S.Run.loads(b) for b in entry["runs"]]
    before = entry if runs is not None else None              # the kept run continued: what it read before is read still
    if runs is None:
        MADE[0] += 1
        runs = make()

    def reading():
        """THE SERIES THE RUNS READ THROUGH THEIR DOORS, {(name, size)}, the kept run's own before them among them: what it is kept by, beside the code (reads_of). Read off the doors, so nothing in the engine's code moves for it."""
        return (set(before["read"]) if before else set()) | {(n_, z_) for d_ in doors for n_, z_, _s in d_._series}

    def kept_as(stood_at, runs_):
        """THE ENTRY, KEYED BY EVERY READ ITS RUNS MADE (answered_keys), and the series read through the doors by who each is (reads_of: a
        security's tickers and splits, a line's own columns)."""
        world_ids, files = answered_keys(key, rec, stood_at, before)
        read = reading()
        return {"key": key, "code": run_code(), "seq": seq, "keep_at": stood_at, "files": files, "world": world_ids, "read": read, "reads": reads_of(read, source, stood_at), "runs": runs_, "made": time.time()}
    with answered.recording() as rec:
        try:
            kept = [r.go(source, end, keep_at=at, progress=told) for r in runs]
        except D.JobCancelled:
            stood = [r.dumps() for r in runs if r.prev is not None and r.halted is None]   # STOPPED BY ITS ASKS: kept as it stands at its last decision, so the same ask later continues from there
            if stood and len(stood) == len(runs):
                got = kept_as(max(r.prev for r in runs) - 1, stood)
                if world_stood(clock):
                    put(key, got, root)   # a nanosecond before the last decision's moment: inside its trading day (a decision at a candle's end sits on the day's boundary - the gate found a Saturday 00:00 in no day)
            raise
    if kept and all(k is not None for k in kept) and all(r.halted is None for r in runs):
        got = kept_as(at, kept)
        if world_stood(clock):
            put(key, got, root)
    return runs


# ---------------------------------------------------------------- A KEPT BUILD BELONGS TO ITS KEY ---
class Unwanted(BaseException):
    """Raised inside a making when nobody wants it any more - every ask that waited for it was cancelled, in this process and in every
    other. A BaseException, as derivations.JobCancelled is: no handler's `except Exception` on the way out swallows it."""


class _Asker:
    """ONE WHO WANTS A MAKING: an ask's job (until its cancel); the making a build is read inside (while that one is wanted: a nested build is
    that making's own work); or, with neither, the machine's own want, which nothing cancels (a background making, a maker's round)."""

    def __init__(self, job, outer):
        self.job, self.outer = job, outer

    def live(self):
        import derivations as D
        if self.outer is not None:
            return self.outer.wanted()
        return not D.is_cancelled(self.job) if self.job else True

    def stop(self):
        """The raise for one who no longer wants it: its cancel, or the making it works for unwanted."""
        import derivations as D
        if self.outer is not None:
            raise Unwanted(self.outer.k)
        raise D.JobCancelled(self.job, D.cancelled_at(self.job))


def _lock_path(path):
    return paths.kept_lock(path)                         # held by the one process making the key, which says its progress in it (FileLock.say)


def _want_path(path, by):
    return paths.kept_want(path, by)                     # held by each process while it has asks waiting on the key


_ME = {}                                            # this process as procs says it ({pid: "pid@born"}): read once, a want's name


def _me():
    import procs
    pid = os.getpid()
    if pid not in _ME:
        _ME[pid] = procs.said(procs.me())
    return _ME[pid]


GIVE_WAY_S = 0.05                                   # how soon a making gives way to a process above it that asks its key: at its first step this long after it last looked


def _swept():
    """THE WANTS OF PROCESSES THAT ENDED, REMOVED: a process that died let its want's lock go with it and left its file. A want found free is
    removed only when the process its name says provably runs no more (procs.gone) - never one a living process is opening or letting go."""
    import procs
    for w_ in paths.all_wants():
        if not fileio.held(w_) and procs.gone(procs.heard(paths.want_by(w_))):
            try:
                fileio.remove(w_)
            except FileNotFoundError:
                pass                                     # swept by another process this instant


@contextlib.contextmanager
def wanting(path):
    """THIS PROCESS WANTS THE KEY KEPT AT `path` while the block runs: its want held (paths.kept_want, where only wants live), saying where it
    stands (env.standing) - what a making below it reads (outranked), and what keeps a making on another process wanted (_wanted_elsewhere).
    Each want begun sweeps the wants of processes that ended (_swept), so what a death leaves lasts until the next want on the computer."""
    _swept()
    w_ = _want_path(path, _me())
    try:
        with fileio.FileLock(w_, wait=None) as lk:
            lk.say(env.standing())
            yield
    finally:
        fileio.remove(w_)                                # this process wants it no more: its want goes with it


def above(wants):
    """THE MACHINE'S WORK GIVES WAY (2026-12-16): does any of these wants (wanting's files), held, say a
    standing above this process's (env.STANDINGS, the machine's one order)."""
    mine = env.STANDINGS.index(env.standing())
    for p_ in wants:
        if fileio.held(p_) and env.STANDINGS.index(fileio.said(p_) or env.SESSION) < mine:
            return True
    return False


def outranked(path):
    """Does a process standing above this one want the key kept at `path` now (above, over the key's wants)."""
    return above(paths.kept_wants(path))


_ONES = {}                                          # key -> its making in this process (_Making)
_ONES_LOCK = threading.Lock()
_IN = threading.local()                             # the making this thread works for: a build read inside it is wanted while it is


class _Making:
    """ONE MAKING OF A KEY IN THIS PROCESS: its askers, how far it is, its value or its error; on its own thread, so an asker's cancel ends
    that asker's wait at once and the making goes on while anyone wants it. On the machine, one process makes the key (the lock beside its
    kept file); this process's making waits there, saying the maker's progress, and reads the kept file when the lock is let go."""

    clock = staticmethod(time.monotonic)            # the clock of the lock's words' rhythm (step); a rig sets its own

    def __init__(self, k, path, said):
        self.k, self.path, self.said = k, path, said
        self.askers = ()                            # ONE VALUE, replaced whole under _ONES_LOCK when an asker joins or leaves (_join, _leave); read without it (wanted_here, at every step)
        self.done = threading.Event()
        self.value = self.error = None
        self.prog = None                            # (done, total): this making's, or the maker's on the machine while this one waits
        self.over = False
        self._wrote = self._wrote_at = None         # the count the lock's words last said, and when (clock)
        self._lock = None                           # the key's lock on the machine while this process makes it
        self._handed = False                        # its lock handed on (hand_lock): let go by whom it was handed to, not at the making's end
        self._looked = None                         # when a step last looked for a process above this one asking the key (outranked; clock)

    def wanted_here(self):
        """Does an asker in this process want it: read with no lock - the askers are one value, never changed in place (a step reads the one
        that stood when it looked, the next step the one after an asker left)."""
        return any(x.live() for x in self.askers)

    def wanted(self):
        """Does anyone want it: an asker here, or a process holding its want for the key."""
        return self.wanted_here() or self._wanted_elsewhere()

    def _wanted_elsewhere(self):
        if self.path is None:
            return False
        mine = _want_path(self.path, _me())
        return any(p != mine and fileio.held(p) for p in paths.kept_wants(self.path))

    def step(self, done, total):
        """THE MAKING'S CHECKPOINT: how far it is, and its stop when nobody wants it. Its askers in this process read the count in memory at
        every step; the lock's words say it to OTHER PROCESSES at the machine's one rhythm (fileio.COUNT_EVERY): at the first step, so a
        waiter sees it began, then once that rhythm has passed since they were last written - never once per decision."""
        self.prog = (int(done), int(total))
        if self._lock is not None and self.prog != self._wrote:
            now = self.clock()
            if self._wrote is None or now - self._wrote_at >= fileio.COUNT_EVERY:
                self._lock.say(json.dumps({"done": self.prog[0], "total": self.prog[1]}))
                self._wrote, self._wrote_at = self.prog, now
        if not self.wanted():
            raise Unwanted(self.k)
        if self.path is not None and (self._looked is None or self.clock() - self._looked >= GIVE_WAY_S):
            self._looked = self.clock()
            if outranked(self.path):
                raise Unwanted(self.k)              # GIVES WAY: what it crossed is kept as an unwanted making keeps it (piece), the one above goes on from there

    def hand_lock(self):
        """THE KEY'S LOCK ON THE MACHINE, HANDED ON BY THE MAKING (piece: to the writer, which lets it go once the kept file is written -
        so the next process to take it reads what this one kept, and no asker waits for the write); its words cleared. None in no file."""
        lk, self._lock = self._lock, None
        if lk is not None:
            self._handed = True
            lk.say("")
        return lk

    def _waiting(self):
        """While another process makes it: this one's stop when nobody here wants it, and the maker's progress read."""
        if not self.wanted_here():
            raise Unwanted(self.k)
        words = fileio.said(_lock_path(self.path))
        if words is not None:
            try:
                p = json.loads(words)
                self.prog = (int(p["done"]), int(p["total"]))
            except ValueError:
                pass                                # met mid-write: the next look reads it whole

    def run(self, held, make, on_):
        answered.within(on_, self._run, held, make)

    def _run(self, held, make):
        import contextlib
        import derivations as D
        D.bind(None)                                # no ask's job speaks for the making: its askers do, at each step
        _IN.making = self
        stack = contextlib.ExitStack()
        lk = None
        try:
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                stack.enter_context(wanting(self.path))
                lk = fileio.FileLock(_lock_path(self.path), wait=None, check=self._waiting).__enter__()
                lk.say("")                          # a maker that died left its last words here: none of this making's
                self._lock = lk
            v = held()                              # made by another process while this one waited: read
            if v is None:
                self.prog = None
                v = make(self.step)
            self.value = v
        except BaseException as e:
            self.error = e
        finally:
            self._lock = None
            try:
                if lk is not None and not self._handed:
                    lk.__exit__(None, None, None)   # the lock's words cleared with it
                stack.close()                       # the want let go and removed with it (wanting)
            except BaseException as e:
                if self.error is None:
                    self.error = e
            _IN.making = None
            with _ONES_LOCK:
                self.over = True
                if _ONES.get(self.k) is self:
                    del _ONES[self.k]
            self.done.set()


def _join(k, path, said, asker, held, make):
    with _ONES_LOCK:
        m = _ONES.get(k)
        start = m is None or m.over
        if start:
            m = _ONES[k] = _Making(k, path, said)
        m.askers = m.askers + (asker,)
    if start:
        threading.Thread(target=asking.carried(m.run), args=(held, make, answered.on()), name="making " + said, daemon=True).start()
    return m


def _leave(m, asker):
    with _ONES_LOCK:
        m.askers = tuple(a for a in m.askers if a is not asker)


def one(k, path, held, make, said):
    """A KEPT BUILD BELONGS TO ITS KEY: MADE ONCE ON THE MACHINE, WANTED BY ITS ASKERS, ITS PROGRESS THEIRS. `held()` the kept value when it
    holds (memory, else its file), else None; `make(step)` makes it, keeps it and returns it, calling step(done, total) at each step; `k`
    the key in this process, `path` its kept file (None: kept in no file, one making per process); `said` what is made, in a pane's words.
    The asker is the asking job (derivations.current), else the making this thread works for, else the machine's own want. Its wait says
    the making's done of total on its job and stops at its cancel; the making stops at its next step when nobody wants it."""
    import derivations as D
    v = held()
    if v is not None:
        return v
    me = _Asker(D.current(), getattr(_IN, "making", None))
    while True:
        m = _join(k, path, said, me, held, make)
        try:
            with D.waiting("a kept build", "making " + said):
                while not m.done.wait(0.1):
                    if not me.live():
                        me.stop()
                    if me.job and m.prog is not None and not D.counting():   # under a loop that counts (derivations.count) the number stays that loop's
                        D.note(me.job, m.prog[0], m.prog[1])
        finally:
            _leave(m, me)
        if isinstance(m.error, Unwanted):
            if not me.live():
                me.stop()
            while path is not None and outranked(path):
                if not me.live():
                    me.stop()
                time.sleep(GIVE_WAY_S)              # IT GAVE WAY: asked again once the process above has what it asked
            continue                                # stopped for want of askers as this one came, or given way: made again
        if isinstance(m.error, asking.NotRead) and asking.allowed():
            continue                                # begun by an ask that may not ask for what is not held: this one may, and it is made again for it
        if m.error is not None:
            raise m.error
        return m.value


def begin(k, path, held, make, said):
    """The kept value when it holds, else None - its making started or joined with the machine's own want, which nothing cancels (a making
    a page asks after by polling: progress)."""
    v = held()
    if v is not None:
        return v
    _join(k, path, said, _Asker(None, None), held, make)
    return None


def progress(k):
    """How far the making of `k` in this process is (done, total) - its own, or the maker's on the machine it waits for - or None."""
    m = _ONES.get(k)
    return m.prog if m is not None else None


def answered_keys(key, rec, at, before=None):
    """WHAT A KEPT ENTRY IS KEYED BY, FROM THE ANSWERS ITS MAKING WAS GIVEN (answered.py: written by the answerers), through
    the moment `at` it is kept at, with the entry it continued (`before`): the world's answers by the world's digest of those cells through
    `at` (world.held_id - recomputed when it is continued: answers_hold), the store's by the store's own clock for exactly the files it
    answered from, begun before `at` (holds). A derivation read by its own key is no read an entry could see move: refused (Unkept).
    -> ({(name, size): digest}, {files})."""
    world_, store_, _line, kept_ = rec.snapshot()
    if kept_:
        raise Unkept("%s read derivations by their own keys, which no kept entry's identity holds: %s" % (key, sorted(str(k_)[:80] for k_ in kept_)[:3]))
    asked = set(world_) | set(before["world"] if before else ())
    files = {f for (_n, _z), (t0_, _t1, fs) in store_.items() if t0_ < at for f in fs} | (set(before["files"]) if before else set())
    return _world_ids(asked, at), files


def answers_hold(entry, cal, store=None):
    """Does a kept entry still hold by what it was answered (answered_keys): no fix logged since it was made touched a file the store
    answered it from, at a session begun before its moment (holds), and the world's digest of every cell the world answered it, through
    that moment, is as it was - a cell laid again with the same content moves nothing, any other move re-makes it."""
    return holds(entry, cal, store) and _world_ids(entry["world"], entry["keep_at"]) == entry["world"]


def _world_ids(asked, at):
    """{(name, size): the world's digest of its cells through `at`} for every (name, size) the world answered - the world read only then."""
    if not asked:
        return {}
    import dataset_query as dq
    import world as W
    ds = dq._load()
    return {(n_, z_): W.held_id(ds, n_, z_, at) for (n_, z_) in asked}


def _code_selftest(chk):
    """ONE CODE IDENTITY: hand modules written to a folder and loaded, every edit against the identity; two processes with other hash seeds and other imports."""
    import subprocess
    import scratch
    SRC = '''"""a module."""
LOOK = 63
SET_OF = {"a", "b", "c", "d", "e", "f"}


def helper(x):
    return x * LOOK


def other(x):
    return x + 1


class Machine:
    width = 3

    def step(self, x):
        return x in {"p", "q", "r", "s", "t"} or helper(x)


def maker(m, n=2):
    """makes it"""
    # a comment
    return m.step(n)
'''
    with scratch.block() as td:
        def load(src, name="cid_hand"):
            p = Path(td) / (name + ".py")
            p.write_text(src, encoding="utf-8")
            spec = importlib.util.spec_from_file_location(name, p)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            was = sys.dont_write_bytecode
            sys.dont_write_bytecode = True                               # a cached file is checked by the source's second and size: a same-length edit within a second would read the older code
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = was
            return mod

        def of(src, *names):
            m = load(src)
            return code_id(*[getattr(m, n) for n in names]) if names else code_id(m)
        base, base_f = of(SRC), of(SRC, "maker")
        chk("A COMMENT, A DOCSTRING, BLANK LINES AND A LINE MOVED ARE NO PART OF IT: a whole module and a function named",
            of(SRC.replace("# a comment", "# another word").replace("makes it", "makes it well").replace("a module.", "the module."), "maker") == base_f
            and of(SRC.replace("# a comment", "# another word").replace("makes it", "makes it well").replace("a module.", "the module.").replace("def helper", "\n\n\ndef helper")) == base)
        chk("...WHAT RUNS IS: a line of a function, a default, the class's method, its plain attribute, a constant a function reads",
            of(SRC.replace("return m.step(n)", "return m.step(n + 1)"), "maker") != base_f and of(SRC.replace("n=2", "n=3"), "maker") != base_f and of(SRC.replace("x * LOOK", "x + LOOK")) != base
            and of(SRC.replace("width = 3", "width = 4"), "Machine") != of(SRC, "Machine") and of(SRC.replace("LOOK = 63", "LOOK = 64"), "helper") != of(SRC, "helper"))
        chk("...A FUNCTION NAMED ALONE IS ITSELF: another function's change does not move it", of(SRC.replace("x + 1", "x + 2"), "maker") == base_f and of(SRC.replace("x + 1", "x + 2")) != base)
        m1 = load(SRC)
        id1 = code_id(m1.maker, follow=True)
        (Path(td) / "cid_hand.py").write_text(SRC.replace("x * LOOK", "x + 9"), encoding="utf-8")
        chk("...THE CODE HASHED IS THE CODE LOADED: a pull landing under a running process moves nothing it keys by", code_id(m1.maker, follow=True) == id1 == _made((m1.maker,), True, ()))
        BUILT = """import math


def used(x):
    return x + 1


def unused(x):
    return x + 2


class Inner:
    def step(self, x):
        return used(x)


class Stranger:
    def step(self, x):
        return x


class Outer:
    def __init__(self, n):
        self.n = n
        self.inner = Inner()

    def step(self, x):
        return self.inner.step(x) * self.n


def build(n):
    return Outer(n), "c", None
"""
        _OURS["cid_built"] = True
        as_built = lambda src, n=5: (lambda m_: built_id(m_.build(n)))(load(src, "cid_built"))
        b0 = as_built(BUILT)
        chk("THE CODE OF A THING AS BUILT: the same source and numbers, the same identity", as_built(BUILT) == b0)
        chk("...the numbers it was built with move it", as_built(BUILT, 6) != b0)
        chk("...a class it holds inside moves it", as_built(BUILT.replace("return used(x)", "return used(x) + 1")) != b0)
        chk("...a function its classes refer to moves it", as_built(BUILT.replace("return x + 1", "return x + 9")) != b0)
        chk("...what it does not hold or refer to moves nothing, even a method of the same name on another class: not every change to the module moves every line", as_built(BUILT.replace("return x + 2", "return x + 9")) == b0 and as_built(BUILT.replace("        return x\n", "        return x * 7\n")) == b0)
        chk("...how the builder chose it moves nothing while it builds the same thing", as_built(BUILT.replace('return Outer(n), "c", None', 'q = n\n    return Outer(q), "c", None')) == b0)
    probe = ("import sys; sys.path.insert(0, %r)\n%s\nimport kept as K\nprint(K.run_code(), K.code_id(sys.modules['indicators'] if 'indicators' in sys.modules else __import__('indicators')))" % (str(HERE), "%s"))
    ran_first = ("import importlib\nfor m_ in reversed(%r): importlib.import_module(m_)\nimport comove, groups, facts, lineage, strategy, engine_chart, indicators, exchange_time as XT_, rule_strategy as RS_\n"   # other modules, in another order,
                 "import kept as K0\nfirst = K0.run_code()\n"                                                                                                       # the identity taken before anything ran,
                 "XT_.Calendar.xnys()\nfor sp_ in ('sma:50', 'sma:200', 'atr:14'): indicators.parse_spec(sp_)\n"   # then the engine's memos filled
                 "rule_ = {'buy': [{'while': [{'src': 'close~s/1D', 'what': 'above', 'obj': {'src': 'sma:50~s/1D'}}], 'exec': 'next_open'}], 'sell': [], 'universe': {'kind': 'sp500'}}\n"
                 "RS_.piece_key(rule_, 'A', '1D'); K0.code_id(lineage.lines, lineage.LineagePath, follow=True)\n"
                 "assert K0._hashed(*K0._walk([importlib.import_module(m_) for m_ in K0.ENGINE], True)) == first, 'the identity walked again after a run is not the one taken before it'") % (ENGINE,)
    outs = []
    for seed, extra in (("1", ""), ("77", "import comove, groups, facts"), ("5", ran_first)):
        r = subprocess.run([sys.executable, "-c", probe % extra], capture_output=True, text=True, env=dict(os.environ, PYTHONHASHSEED=seed), timeout=300)
        outs.append(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:])
    chk("A RUN'S CODE IS THE SAME NUMBER IN EVERY PROCESS: other hash seeds, other modules imported first and in another order, and the engine's memos filled by a run - and walked again after that run, the number taken before it (2026-11-06: a memo filled at run time and read by the walk would make every kept run a remaking in another process, silently)",
        outs[0] == outs[1] == outs[2] and len(outs[0].split()) == 2, outs)
    asks = ("import os, sys; sys.path.insert(0, %r); lists = []\nhere = lambda p: os.path.normcase(os.path.abspath(str(p or '.'))) == os.path.normcase(%r)\n"
            "def heard(event, args):\n    if event in ('os.listdir', 'os.scandir') and here(args[0]) and not sys._getframe(1).f_code.co_filename.startswith('<frozen importlib'):\n        lists.append(event)\n"
            "sys.addaudithook(heard)\nimport kept as K\nK.run_code()\nprint(len(lists), K._ours('simulate'), K._ours('numpy'), K._ours('no_such_module'))") % (str(HERE), str(HERE))
    r = subprocess.run([sys.executable, "-c", asks], capture_output=True, text=True, timeout=300)
    chk("A DERIVATION'S CODE IS THE MODULES IT NAMES: each asked for by its own name and the library never listed, so a new file there is no part of what was read",
        r.stdout.split() == ["0", "True", "False", "False"], (r.stdout, r.stderr[-300:]))
    fns = _walk([importlib.import_module(m) for m in ENGINE], True)[0]
    mods = {k.split(".")[0] for k in fns}
    chk("...AND IT IS WHAT MAKES A RUN: the engine and the strategies in it, none of the data's own layers nor the server (%d functions over %d modules)" % (len(fns), len(mods)),
        {"simulate", "matcher", "execution", "rule_strategy", "timeline"} <= mods and not (mods & NOT_THE_CODE) and "lines" in NOT_THE_CODE and "serve" not in mods and not any(k.endswith(".build_matrix") or k.endswith(".keep_cube") or "selftest" in k for k in fns), sorted(mods))


_ONE_CHILD = r'''
import json, os, sys, threading, time
sys.path.insert(0, {lib!r})
from pathlib import Path
import derivations as D, fileio, kept as KP
path, log, here, name, N, DT = Path({path!r}), Path({log!r}), Path({here!r}), {name!r}, {n!r}, {dt!r}
(here / ("pid." + name)).write_text(KP._me())                 # the process as its want names it (paths.kept_want)
def held():
    return path.read_bytes() if path.exists() else None
def make(step):
    for i in range(N):
        with open(log, "a") as f:
            f.write("step %d %d %.4f\n" % (os.getpid(), i, time.time()))
        step(i, N)
        while i == 0 and not (here / "go").exists():   # the maker holds at its first step until the rig has seen every role in place
            step(i, N)
            time.sleep(0.01)
        time.sleep(DT)
    data = ("made by %d" % os.getpid()).encode()
    fileio.write_bytes(path, data)
    with open(log, "a") as f:
        f.write("made %d %.4f\n" % (os.getpid(), time.time()))
    return data
job = "rig-%d" % os.getpid()
seen = []
def watch():
    while True:
        p = D.get_progress(job)
        if p and p["total"]:
            seen.append((p["done"], p["total"], p["said"]))
        time.sleep(0.02)
def cancelling():
    while not (here / ("cancel." + name)).exists():
        time.sleep(0.005)
    with open(log, "a") as f:
        f.write("cancel %d %.4f\n" % (os.getpid(), time.time()))
    D.cancel_job(job)
threading.Thread(target=watch, daemon=True).start()
threading.Thread(target=cancelling, daemon=True).start()
D.bind(job)
out = {{"pid": os.getpid()}}
try:
    out["got"] = KP.one(("rig", str(path)), path, held, make, "a rig's table").decode()
except D.JobCancelled as e:
    out["after_ms"] = e.after_ms()
out["seen"] = seen[-1] if seen else None
out["first_seen"] = seen[0] if seen else None
with open(here / ("ended." + name), "w") as f:
    f.write("1")
for m in list(KP._ONES.values()):
    m.done.wait()                                   # a process lives on: its making goes on while it is wanted, here or elsewhere
time.sleep(0.3)
print("OUT " + json.dumps(out), flush=True)
'''


def _one_selftest(chk):
    """A KEPT BUILD BELONGS TO ITS KEY: three processes asking one key; a cancel with one asker; a cancel while another process asks; the
    askers' words. EVERY ROLE IS PLACED BY WHAT IS SEEN, never by time: the maker is started alone and is the maker once its lock is held and
    its first step said (it then holds there until `go`); each other asker is seen waiting by its want file; a cancel is sent, then seen."""
    import subprocess
    import scratch
    import json as _json
    import derivations as D
    lib = str(Path(__file__).resolve().parent)

    def child(d, name, n=30, dt=0.05):
        code = _ONE_CHILD.format(lib=lib, path=str(Path(d) / "table.bin"), log=str(Path(d) / "log.txt"), here=str(d), name=name, n=n, dt=dt)
        return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def until(cond, what):
        t0_ = time.time()
        while not cond():
            if time.time() - t0_ > 60:
                raise RuntimeError("the rig never saw " + what)
            time.sleep(0.005)

    def pid_of(d, name):
        f_ = Path(d) / ("pid." + name)
        until(lambda: f_.exists() and f_.read_text().strip(), name + "'s pid")
        return f_.read_text().strip()

    def making(d, name):
        lk_ = Path(d) / "table.bin.making"
        pid_of(d, name)
        until(lambda: fileio.held(lk_) and fileio.said(lk_), name + " making (its lock held, its first step said)")

    def waiting(d, name):
        w_ = _want_path(Path(d) / "table.bin", pid_of(d, name))
        until(w_.exists, name + " waiting (its want file)")

    def send(d, what):
        (Path(d) / what).write_text("1")

    def out_of(p):
        o, e = p.communicate(timeout=120)
        got = [ln_ for ln_ in o.splitlines() if ln_.startswith("OUT ")]
        return _json.loads(got[-1][4:]) if got else {"error": (e or o)[-600:]}

    def log_of(d):
        return [ln_.split() for ln_ in (Path(d) / "log.txt").read_text().splitlines()] if (Path(d) / "log.txt").exists() else []
    with scratch.block() as d:
        stop_reading, read_seen = threading.Event(), []

        def reader():                                              # A READER THAT HOLDS ON: the lock's file open from the first look to after the maker's end, its words and every want read all along
            lk_, fh_ = Path(d) / "table.bin.making", None
            while not stop_reading.is_set():
                if fh_ is None and lk_.exists():
                    fh_ = open(lk_, "rb")
                read_seen.append(fileio.said(lk_))
                for w_ in paths.kept_wants(Path(d) / "table.bin"):
                    fileio.held(w_)
                time.sleep(0.005)
            if fh_ is not None:
                fh_.close()
        rt = threading.Thread(target=reader)
        rt.start()
        ps = [child(d, "a")]
        making(d, "a")                                             # the first IS the maker; then two more ask the same key and are seen waiting
        ps += [child(d, "b"), child(d, "c")]
        waiting(d, "b")
        waiting(d, "c")
        send(d, "go")
        outs = [out_of(p) for p in ps]
        left = sorted(p_.name for p_ in Path(d).iterdir() if p_.name.startswith("table.bin"))
        words_left = fileio.said(Path(d) / "table.bin.making")
        stop_reading.set()
        rt.join()
        L = log_of(d)
        makers = sorted({r_[1] for r_ in L if r_[0] == "made"})
        stepped = sorted({r_[1] for r_ in L if r_[0] == "step"})
        chk("ONE MAKING PER KEY ON THE MACHINE: three processes ask one key - one makes it, two wait and read its file; the same bytes for all three",
            len(makers) == 1 and stepped == makers and len({o_.get("got") for o_ in outs}) == 1 and outs[0].get("got") == "made by %s" % makers[0], (makers, stepped, outs))
        w_ = outs[2].get("seen")
        chk("...EVERY ASK WAITING ON IT CARRIES ITS PROGRESS: a waiting process's job says the maker's done of total and what is made (derivations.get_progress, the pane's poll)",
            w_ is not None and w_[1] == 30 and 0 < w_[0] < 30 and w_[2] == "making a rig's table" and outs[1].get("first_seen") is not None, (outs[1], outs[2]))
        chk("...NOTHING OF THE MAKING IS LEFT, A READER HOLDING THE LOCK'S FILE OPEN ACROSS THE MAKER'S END: beside the kept file only its lock, held by nobody and saying nothing; no want; the progress was read in the lock's own file meanwhile",
            left == ["table.bin", "table.bin.making"] and not paths.kept_wants(Path(d) / "table.bin") and words_left is None and not fileio.held(Path(d) / "table.bin.making") and any(w_ for w_ in read_seen),
            (left, words_left, sum(1 for w_ in read_seen if w_)))
    with scratch.block() as d:
        p_ = child(d, "a", n=40, dt=0.1)
        making(d, "a")
        send(d, "cancel.a")                                         # sent, never timed: the maker is held at its first step, its only asker cancelled
        o_ = out_of(p_)
        L = log_of(d)
        t_c = [float(r_[2]) for r_ in L if r_[0] == "cancel"]
        after = [r_ for r_ in L if r_[0] == "step" and t_c and float(r_[3]) > t_c[0]]
        chk("A CANCEL WITH ONE ASKER STOPS THE MAKING WITHIN ONE STEP: its ask answers at its cancel, the making takes no step after the one it is in, nothing is kept; its lock is held by nobody and says nothing, its last words cleared with it",
            bool(t_c) and o_.get("after_ms") is not None and o_["after_ms"] < 300 and len(after) <= 1 and not any(r_[0] == "made" for r_ in L) and not (Path(d) / "table.bin").exists()
            and fileio.said(Path(d) / "table.bin.making") is None and not fileio.held(Path(d) / "table.bin.making"), (o_, after, fileio.said(Path(d) / "table.bin.making")))
    with scratch.block() as d:
        a_ = child(d, "a")
        making(d, "a")
        b_ = child(d, "b")
        waiting(d, "b")
        send(d, "cancel.a")                                         # the maker's own ask cancelled while the other is seen waiting
        until((Path(d) / "ended.a").exists, "a's ask answered")
        send(d, "go")
        oa, ob = out_of(a_), out_of(b_)
        L = log_of(d)
        makers = sorted({r_[1] for r_ in L if r_[0] == "made"})
        chk("A CANCEL WITH TWO ASKERS LEAVES IT RUNNING FOR THE OTHER: the maker's own ask is cancelled and answers at once; the making goes on, made once, and the other process reads it",
            oa.get("after_ms") is not None and oa["after_ms"] < 300 and makers == [str(oa.get("pid"))] and ob.get("got") == "made by %s" % oa.get("pid")
            and len({r_[1] for r_ in L if r_[0] == "step"}) == 1, (oa, ob, makers))
    # in one process: two asks, one cancelled; a build read inside a making is that making's own work
    made_n, steps = [0], []
    with scratch.block() as d:
        pth = Path(d) / "x.bin"

        def mk(step):
            made_n[0] += 1
            for i in range(40):
                steps.append(time.time())
                step(i, 40)
                time.sleep(0.03)
            return "made"
        res = {}

        def ask(job):
            D.bind(job)
            try:
                res[job] = one(("rig-in", str(pth)), pth, lambda: None, mk, "a rig's table")
            except D.JobCancelled:
                res[job] = ("cancelled", time.time())
        ts = [threading.Thread(target=ask, args=("in-a",)), threading.Thread(target=ask, args=("in-b",))]
        for t_ in ts:
            t_.start()
        k_in = ("rig-in", str(pth))
        until(lambda: k_in in _ONES and len(_ONES[k_in].askers) == 2 and steps, "both asks on one making, and its first step")
        D.cancel_job("in-a")                                        # sent once both are seen asking
        for t_ in ts:
            t_.join()
        chk("...in one process the same: the cancelled ask answers at its cancel, the making goes on for the other and is made once",
            res.get("in-b") == "made" and isinstance(res.get("in-a"), tuple) and made_n[0] == 1 and len(steps) == 40, (res, made_n, len(steps)))
        let, begun, met = threading.Event(), threading.Event(), {}

        def asks_more(step):                                        # a making that reaches what is not held: where it may ask, it has it
            begun.set()
            let.wait(20)
            if not asking.allowed():
                raise asking.NotRead("a rig's candles")
            return "whole"

        def ask_as(who, may):
            with asking.within(may):
                try:
                    met[who] = one(("rig-more", str(pth)), Path(d) / "more.bin", lambda: None, asks_more, "a rig's table")
                except asking.NotRead as ex:
                    met[who] = str(ex)
        t_dev, t_own = threading.Thread(target=ask_as, args=("a device's", False)), threading.Thread(target=ask_as, args=("this computer's", True))
        t_dev.start()
        begun.wait(20)
        t_own.start()
        until(lambda: len(_ONES[("rig-more", str(pth))].askers) == 2, "both asks on the device's making")
        let.set()
        for t_ in (t_dev, t_own):
            t_.join(20)
        chk("A MAKING IS ALLOWED WHAT ITS ASKER IS, on its own thread: one a device began stops at what is not held, in words, for the device alone - this computer's ask that joined it has it made again, whole",
            met == {"a device's": str(asking.NotRead("a rig's candles")), "this computer's": "whole"}, met)
        inner_steps, outer_res = [], {}

        def inner_mk(step):
            for i in range(200):
                inner_steps.append(time.time())
                step(i, 200)
                time.sleep(0.02)
            return "inner"

        def outer_mk(step):
            step(0, 1)
            return one(("rig-inner", str(pth)), Path(d) / "inner.bin", lambda: None, inner_mk, "a rig's inner table")

        def ask_outer():
            D.bind("out-a")
            try:
                outer_res["v"] = one(("rig-outer", str(pth)), Path(d) / "outer.bin", lambda: None, outer_mk, "a rig's outer table")
            except D.JobCancelled:
                outer_res["at"] = time.time()
        t_ = threading.Thread(target=ask_outer)
        t_.start()
        until(lambda: inner_steps, "the inner making's first step")
        D.cancel_job("out-a")                                       # sent once the nested making is seen under way
        t_.join()
        time.sleep(0.5)
        late = [s_ for s_ in inner_steps if s_ > outer_res.get("at", 0) + 0.1]
        chk("...A BUILD READ INSIDE A MAKING IS THAT MAKING'S WORK: its only asker cancelled, the outer making stops and the inner one with it",
            "at" in outer_res and not late and len(inner_steps) < 200 and not _ONES, (outer_res, len(inner_steps), len(late), list(_ONES)))


_ONCE_PROBE = r'''
import sys, threading
sys.path.insert(0, {lib!r})
import kept as K
walks, walk_was = [], K._walk
K._walk = lambda *a, **k: (walks.append(1), walk_was(*a, **k))[1]
gate = threading.Barrier(8)
got = []
def ask():
    gate.wait()
    got.append(K.run_code())
ths = [threading.Thread(target=ask) for _ in range(8)]
[t.start() for t in ths]
[t.join() for t in ths]
for _ in range(8):
    got.append(K.run_code())
print(len(walks), len(set(got)))
'''


_GIVE_CHILD = r'''
import json, os, sys, time
sys.path.insert(0, {lib!r})
from pathlib import Path
import kept as KP
path, part, N, DT, HOLD = Path({path!r}), Path({path!r} + ".part"), {n!r}, float(sys.argv[1]), int(sys.argv[2])
here = path.parent
def held():
    return path.read_bytes() if path.exists() else None
def make(step):
    i0 = int(part.read_text()) if part.exists() else 0   # what a making crossed is kept: the next goes on from there
    for i in range(i0, N):
        step(i, N)
        if i == HOLD:                                    # the making below holds inside a step, HOLD crossed, until the rig has seen the ask from above
            (here / "holding").write_text("1")
            while not (here / "go").exists():
                time.sleep(0.01)
        time.sleep(DT)
        part.write_text(str(i + 1))
        with open({log!r}, "a") as f:
            f.write("step %d %d\n" % (os.getpid(), i))
    data = ("made by %d" % os.getpid()).encode()
    path.write_bytes(data)
    return data
t0 = time.perf_counter()
got = KP.one(("give",), path, held, make, "a rig's key")
print("OUT " + json.dumps({{"secs": time.perf_counter() - t0, "got": got.decode(), "pid": os.getpid()}}), flush=True)
'''


def _give_way_selftest(chk):
    """THE MACHINE'S WORK GIVES WAY (2026-12-16), two real processes: a making standing below (a session's
    own, at a slow pace) is under way when a process standing above it (the machine's background) asks the same key - the one below lets go at
    its next step, what it crossed kept, and the one above goes on from there. GIVING WAY IS JUDGED BY STEPS (2026-12-21): the law is about
    work crossed and by whom, read from the making's own log, never two runs' seconds compared (the machine's load at two moments). EVERY ROLE
    IS PLACED BY WHAT IS SEEN: the one below holds inside its step `half` (half crossed) until the rig has seen the ask from above (its want,
    held, saying the background), so at the ask exactly `half` steps are crossed and `n - half` are left."""
    import subprocess
    import scratch
    lib = str(Path(__file__).resolve().parent)
    n_, half = 40, 20

    def child(d, standing, dt, hold):
        code = _GIVE_CHILD.format(lib=lib, path=str(Path(d) / "run.bin"), log=str(Path(d) / "log.txt"), n=n_)
        return subprocess.Popen([sys.executable, "-c", code, str(dt), str(hold)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=dict(os.environ, ORCHARD_PRIORITY=standing))

    def out_of(p):
        o, e = p.communicate(timeout=120)
        got = [ln_ for ln_ in o.splitlines() if ln_.startswith("OUT ")]
        return json.loads(got[-1][4:]) if got else {"error": (e or o)[-600:]}

    def until(cond, what):
        t0_ = time.time()
        while not cond():
            if time.time() - t0_ > 60:
                raise RuntimeError("the rig never saw " + what)
            time.sleep(0.01)

    def steps(d):
        f_ = Path(d) / "log.txt"
        rows = [ln_.split() for ln_ in f_.read_text().splitlines()] if f_.exists() else []
        out = {}
        for r_ in rows:
            out.setdefault(r_[1], []).append(int(r_[2]))
        return out
    with scratch.block() as d:
        alone = out_of(child(d, env.BACKGROUND, 0.02, -1))       # information only: the same making with nothing below it
    with scratch.block() as d:
        run = Path(d) / "run.bin"
        below = child(d, env.SESSION, 0.25, half)                # the slow pace of work below: what an ask from above would wait at
        until((Path(d) / "holding").exists, "the making below holding with half its steps crossed")
        above_p = child(d, env.BACKGROUND, 0.02, -1)
        until(lambda: any(fileio.held(w_) and fileio.said(w_) == env.BACKGROUND for w_ in paths.kept_wants(run)), "the ask from above (its want)")
        (Path(d) / "go").write_text("1")
        above, low = out_of(above_p), out_of(below)
        st = steps(d)
    mine_above, mine_below = st.get(str(above.get("pid")), []), st.get(str(low.get("pid")), [])
    after_ask = len(mine_below) - half                           # the one below had crossed exactly `half` when the ask was seen; it held until then
    chk("THE MACHINE'S WORK GIVES WAY (two real processes), JUDGED BY STEPS: a process above asks a key whose making below has crossed %d of %d steps; "
        "the one below crosses %d more (at most the one it is in) and lets go; the one above makes %d (at most the %d left, never the %d again); each step made once "
        "between them; the one below then reads what the one above made (information: answered in %.2f s, the same making alone %.2f s)"
        % (half, n_, after_ask, len(mine_above), n_ - half, n_, above.get("secs", -1), alone.get("secs", -1)),
        0 <= after_ask <= 1 and 0 < len(mine_above) <= n_ - half and sorted(mine_below + mine_above) == list(range(n_))
        and above.get("got") == "made by %s" % above.get("pid") and low.get("got") == above.get("got"),
        (alone, above, low, st))


def _wants_look_selftest(chk):
    """A LOOK FOR WANTS COSTS WHAT IS WANTED, NEVER WHAT IS KEPT (2026-12-16, by count): a kept folder of 3000 files that are nobody's wants,
    three wants held on the computer (two of one key, one of another); a look by outranked and by _wanted_elsewhere reads as many directory
    entries as there are wants (os.scandir's yields, counted). Then the sweep: a free want whose process ended goes at the next want begun,
    a free want whose process lives (one about to lock it) stands."""
    import subprocess
    import procs
    import scratch
    wants_was, scandir_was = paths.WANTS, os.scandir
    read = [0]

    class Counted:
        def __init__(self, it):
            self.it = it

        def __enter__(self):
            self.it.__enter__()
            return self

        def __exit__(self, *a_):
            return self.it.__exit__(*a_)

        def __iter__(self):
            for e_ in self.it:
                read[0] += 1
                yield e_
    with scratch.block() as d:
        paths.WANTS = Path(d) / "wants"
        runs = Path(d) / "runs"
        runs.mkdir()
        for i in range(3000):
            (runs / ("k%04d.pkl" % i)).write_bytes(b"")
        key, other = runs / "k0001.pkl", runs / "k0002.pkl"
        holders = []
        try:
            for path_, by_, says in ((key, "1@1", env.STANDINGS[0]), (key, "2@2", env.SESSION), (other, "3@3", env.STANDINGS[0])):
                lk = fileio.FileLock(paths.kept_want(path_, by_), wait=None).__enter__()
                lk.say(says)
                holders.append(lk)
            os.scandir = lambda p_=".": Counted(scandir_was(p_))
            try:
                got_out = outranked(key)
                n_out, read[0] = read[0], 0
                got_else = _Making(("rig wants",), key, "a rig's key")._wanted_elsewhere()
                n_else = read[0]
            finally:
                os.scandir = scandir_was
            chk("A LOOK FOR WANTS COSTS WHAT IS WANTED, NEVER WHAT IS KEPT: beside %d kept files, outranked read %d directory entries and _wanted_elsewhere %d - "
                "the %d wants on the computer; the key's wants read (outranked %s, wanted elsewhere %s)" % (sum(1 for _ in runs.iterdir()), n_out, n_else, len(holders), got_out, got_else),
                n_out == len(holders) and n_else == len(holders) and got_out == (env.standing() != env.STANDINGS[0]) and got_else, (n_out, n_else, got_out, got_else))
        finally:
            for lk in holders:
                lk.__exit__(None, None, None)
            for w_ in paths.all_wants():
                fileio.remove(w_)
        dead = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        dead_by = procs.said(procs.of(dead.pid))                    # read while its handle is held: the pid is that process's
        dead.stdin.close()
        dead.wait()
        try:
            for by_ in (dead_by, _me()):
                paths.kept_want(key, by_).parent.mkdir(parents=True, exist_ok=True)
                paths.kept_want(key, by_).write_bytes(b"")          # a want's file whose lock is free: its process ended, or is just about to lock it
            with wanting(other):
                during = sorted(p_.name for p_ in paths.all_wants())
            after = sorted(p_.name for p_ in paths.all_wants())
            chk("...A DEAD PROCESS'S WANT IS SWEPT AT THE NEXT WANT, A LIVING ONE'S STANDS: the want of an ended process removed, the free want of this living one "
                "kept, the new want held while wanted and gone after (%s)" % (after,),
                after == [paths.kept_want(key, _me()).name] and paths.kept_want(other, _me()).name in during and len(during) == 2, (during, after))
        finally:
            for w_ in paths.all_wants():
                fileio.remove(w_)
            paths.WANTS = wants_was


def _identity_once_selftest(chk):
    """A CODE IDENTITY IS MADE ONCE PER PROCESS: the code a process loaded is one version for its life, so a code identity is walked by its
    first asker and read by every other - never once per ask. Counted by the walks themselves, in a fresh process whose run identity no one
    has asked yet: eight asks at once, then eight more."""
    import subprocess
    r = subprocess.run([sys.executable, "-c", _ONCE_PROBE.format(lib=str(HERE))], capture_output=True, text=True, timeout=300)
    out = (r.stdout.strip().splitlines() or [r.stderr[-300:]])[-1]
    chk("A CODE IDENTITY IS MADE ONCE PER PROCESS: a run's code asked by eight asks at once and eight after - one walk, one identity (it had been one walk per ask in flight, each ask's walk taking the others' time: a page asking again every quarter second held a compute child in walks for minutes)",
        out == "1 1", out)
    walks_was = WALKS[0]
    for _ in range(5):
        run_code()
        code_id(_walk, follow=True)
    chk("...and a code identity asked again reads what was made: five asks of two identities, at most the two walks", WALKS[0] - walks_was <= 2, WALKS[0] - walks_was)


def _constants_selftest(chk):
    """A KEPT DERIVATION'S CODE IS NO PROCESS'S MEMORY: a code identity is the same however much work the process has done, and no module
    a code identity follows writes a name that code identity reads as a constant."""
    import ast
    import comove as cm
    import lineage as LN
    before = _made((LN._build,), True, ())                         # walked afresh each time: code_id itself walks once per process
    was = cm._STRUCTS_MADE[0]
    cm._STRUCTS_MADE[0] += 7                                      # a process that has made seven structures
    after_ = _made((LN._build,), True, ())
    cm._STRUCTS_MADE[0] = was
    chk("A KEPT DERIVATION'S CODE IS NO PROCESS'S MEMORY: the lineage table's code identity is the same after a process has made structures (it had been one key per process for one table)",
        before == after_, (before, after_))
    mut = {"append", "add", "update", "pop", "clear", "setdefault", "extend", "remove", "insert", "discard", "popitem", "sort", "reverse"}
    shapes = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
    written = []
    for f_ in sorted(HERE.glob("*.py")):
        if f_.stem in NOT_THE_CODE:
            continue
        tree = ast.parse(f_.read_text(encoding="utf-8"))
        consts = {t_.id for st_ in tree.body if isinstance(st_, ast.Assign) and isinstance(st_.value, shapes) for t_ in st_.targets
                  if isinstance(t_, ast.Name) and t_.id.isupper() and not t_.id.startswith("_")}
        rigs = {id(n_) for fn_ in ast.walk(tree) if isinstance(fn_, ast.FunctionDef) and ("selftest" in fn_.name or fn_.name.endswith("_rig")) for n_ in ast.walk(fn_)}
        for n_ in ast.walk(tree):
            if id(n_) in rigs:
                continue
            hit = None
            if isinstance(n_, (ast.Assign, ast.AugAssign)):
                for t_ in (n_.targets if isinstance(n_, ast.Assign) else [n_.target]):
                    if isinstance(t_, ast.Subscript) and isinstance(t_.value, ast.Name) and t_.value.id in consts:
                        hit = t_.value.id
            elif isinstance(n_, ast.Call) and isinstance(n_.func, ast.Attribute) and n_.func.attr in mut and isinstance(n_.func.value, ast.Name) and n_.func.value.id in consts:
                hit = n_.func.value.id
            if hit:
                written.append("%s:%d %s" % (f_.name, n_.lineno, hit))
    chk("...A CONSTANT OF THE CODE IS NEVER WRITTEN: no module a code identity follows writes a public upper-case list, dict or set outside its rigs (such a name is read as code: kept._constant)",
        not written, written)


def _answered_world_selftest(chk):
    """KEYED BY WHAT THE REAL ANSWERERS WROTE, over a scratch store and world (candles._rig_world - the store's own files, the world's own
    digests, no stand-in answerer): A and C held by the world through their 25th of 30 days, B held by none. A piece and a kept chart run of
    each, made, then asked again; A's cell moved and the digests laid again; a correction of the market's day file logged in the store's
    fix log. What the world answered moves on the cell, what the store answered on the fix, an untouched name on neither."""
    import candle_store as cs_
    import candles as C
    import polygon_fetch as pf_
    import rule_strategy as RS
    import simulate as S
    import timeline as TL
    import world as W
    DAY = C.DATASET_SIZE
    turn = {"buy": [{"when": {"src": "swingsclwig20:2", "what": "upturn"}, "exec": "next_open"}], "sell": [{"when": {"src": "swingsclwig20:2", "what": "downturn"}, "exec": "next_open"}]}
    with C._rig_world(["A", "B", "C"], 30, ["A", "C"], 25) as R:
        cal = R.cal
        cut = R.day(29)[1]

        class Live(TL.Truncated):
            def latest(self):
                return self._cut
        src = lambda: Live(TL.StoreSource(), cal, cut)
        made = {}

        def make_of(n):
            def mk():
                made[n] = made.get(n, 0) + 1
                return [S.Run(RS.Rule(n, turn, DAY), [n], cal)]
            return mk
        first, reach = R.day(0)[0], int(R.ends[-1])

        def pieces():
            out = {}
            for n in R.names:
                t_ = tally()
                piece(("answered piece", n), lambda n_=n: make_of(n_)()[0], src(), first, reach, lambda t__: "the declared read", root=R.td / "runs")
                out[n] = (t_["made"], t_["decisions stepped"])
            return out

        def gos():
            was = dict(made)
            for n in R.names:
                go(("answered go", n), make_of(n), src(), root=R.td / "runs")
            return {n: made.get(n, 0) - was.get(n, 0) for n in R.names}
        p1, g1 = pieces(), gos()
        p2, g2 = pieces(), gos()
        a = R.ds["matrix"]["row"]["A"]
        R.cells[a, 10, W.FIELDS.index("c")] *= 1.01                         # A's close of its 11th day laid again with another number
        R.relay()
        p3, g3 = pieces(), gos()
        cs_.log_fix(DAY, pf_.MARKET, R.date(5))                             # the vendor corrects the 6th session of the market's day file
        p4, g4 = pieces(), gos()
    tail = p2["C"][1]                                                      # what a continued piece steps: the candles past the laid end, never kept
    still = lambda p_, n_: p_[n_] == (0, tail)
    chk("KEYED BY WHAT THE REAL ANSWERERS WROTE (a scratch store and world, no stand-in): made, every piece and chart run of A, B and C from the first candle; asked again, every one continued - the pieces stepping only the candles past the laid end",
        all(p1[n] == p1["A"] and p1[n][0] == 1 for n in "ABC") and all(g1[n] == 1 for n in "ABC") and all(still(p2, n) for n in "ABC") and 0 < tail < p1["A"][1] and all(g2[n] == 0 for n in "ABC"),
        (p1, g1, p2, g2))
    chk("...A's cell moved and laid again: A's piece steps again from before it and its chart run is made again - by the world's digest of what it was answered; B and C as they were",
        p3["A"][1] > tail and g3["A"] == 1 and still(p3, "B") and still(p3, "C") and g3["B"] == 0 and g3["C"] == 0, (p3, g3))
    chk("...a correction of the market's day file logged: B, which the store answered from that file, steps again and its chart run is made again; A and C, which the world answered there, as they were",
        p4["B"][1] > tail and g4["B"] == 1 and still(p4, "A") and still(p4, "C") and g4["A"] == 0 and g4["C"] == 0, (p4, g4))


def _words_rhythm_selftest(chk):
    """A MAKING'S COUNT IS SAID TO OTHER PROCESSES AT THE MACHINE'S ONE RHYTHM (fileio.COUNT_EVERY), its own count in memory at every step:
    a clock of the rig's own, so no time passes but what it says."""
    class Words:
        def __init__(self):
            self.said = []

        def say(self, text):
            self.said.append(text)
    now = [1000.0]

    def stepped(n, span):
        """A making of n steps over `span` rhythms: (how many times its words were written, its count in memory exact at every step)."""
        m = _Making(("rig words",), None, "a rig's words")
        m.clock = lambda: now[0]
        m.askers = (_Asker(None, None),)                         # the machine's own want: wanted at every step
        m._lock = w = Words()
        exact = True
        for i in range(n):
            m.step(i, n)
            exact = exact and m.prog == (i, n)
            now[0] += span * fileio.COUNT_EVERY / n
        return len(w.said), exact, w.said[:1]
    one_r = stepped(100000, 0.5)
    many = {k: stepped(20000, k) for k in (3, 10)}
    chk("A MAKING'S WORDS ARE WRITTEN AT THE ONE RHYTHM, ITS COUNT IN MEMORY AT EVERY STEP: 100000 steps inside one rhythm write them once (at the first step: %s); over 3 and 10 rhythms %d and %d times; the count in memory exact at every step"
        % (one_r[2], many[3][0], many[10][0]),
        one_r[0] == 1 and one_r[2] == [json.dumps({"done": 0, "total": 100000})] and 3 <= many[3][0] <= 4 and 10 <= many[10][0] <= 11 and one_r[1] and many[3][1] and many[10][1],
        (one_r, many))


def _step_lock_selftest(chk):
    """A MAKING'S STEP TAKES NO LOCK (it runs at every decision, 1.37 million in one making of a strategy): its askers are one value replaced
    whole under _ONES_LOCK when one joins or leaves, read without it at every step; the stop comes at the next step after the last asker's
    cancel, and no asker elsewhere is asked (no folder listed) while one here wants it. A lock of the rig's own counts every take."""
    global _ONES_LOCK

    class Counted:
        def __init__(self, inner):
            self.inner, self.n = inner, 0

        def __enter__(self):
            self.n += 1
            return self.inner.__enter__()

        def __exit__(self, *a_):
            return self.inner.__exit__(*a_)

    class Flag:
        def __init__(self):
            self.on = True

        def live(self):
            return self.on
    real, listed = _ONES_LOCK, [0]
    real_elsewhere = _Making._wanted_elsewhere

    def counted_elsewhere(self_):
        listed[0] += 1
        return real_elsewhere(self_)
    m = _Making(("rig step",), None, "a rig's step")
    a_, b_ = Flag(), Flag()
    _ONES_LOCK = Counted(real)
    _Making._wanted_elsewhere = counted_elsewhere
    try:
        for x_ in (a_, b_):
            with _ONES_LOCK:
                m.askers = m.askers + (x_,)
        joined = _ONES_LOCK.n
        for i in range(100000):
            m.step(i, 100000)
        took = _ONES_LOCK.n - joined
        a_.on = False
        m.step(1, 2)                                                   # one asker left wants it: it goes on
        b_.on = False
        stopped = None
        try:
            m.step(2, 2)
        except Unwanted:
            stopped = "at the next step"
    finally:
        _ONES_LOCK = real
        _Making._wanted_elsewhere = real_elsewhere
    chk("A MAKING'S STEP TAKES NO LOCK: 100000 steps took _ONES_LOCK %d times (the two joins %d); with one asker cancelled it goes on, with the last cancelled it stops %s; "
        "the askers elsewhere were asked %d times while one here wanted it" % (took, joined, stopped, listed[0] - 1),
        took == 0 and joined == 2 and stopped == "at the next step" and listed[0] == 1, (took, joined, stopped, listed))


def _rig_door_tape(moved=None, n=300, seed=7):
    """THE DOOR'S RIGS' TAPE: T and a line L it reads (a rule buying while T's 5-candle return is above L's, selling while below), n
    trading days from 2024-01-02, the same in every process; `moved` the index of L's candle whose close is moved. -> (cal, size, days,
    source, rule)."""
    import random
    import timeline as TL
    cal = XT.Calendar.xnys()
    size = XT.size_named(1, "day")
    k0 = cal.index("2024-01-02")
    def walk(px, rng):                                       # each series its own draws: a longer tape is this one with candles after it
        out = []
        for d in cal.dates[k0:k0 + n]:
            o = px * (1 + rng.gauss(0, 0.006))
            c = o * (1 + rng.gauss(0, 0.018))
            out.append({"date": d, "o": o, "h": max(o, c) * 1.003, "l": min(o, c) * 0.997, "c": c, "v": 1000})
            px = c
        return out
    T, L = walk(100.0, random.Random(seed)), walk(100.0, random.Random(seed + 1))
    if moved is not None:
        L[moved] = dict(L[moved], c=L[moved]["c"] * 1.07, h=L[moved]["h"] * 1.07)
    rule = {"buy": [{"while": [{"src": "ret:5~s/%s" % size, "what": "above", "obj": {"src": "ret:5~sL/%s" % size}}], "exec": "next_open"}],
            "sell": [{"while": [{"src": "ret:5~s/%s" % size, "what": "below", "obj": {"src": "ret:5~sL/%s" % size}}], "exec": "next_open"}]}
    return cal, size, T, TL.TapeSource({"T": [(size, T)], "L": [(size, L)]}), rule


def _rig_built_id(source, n, z, at):
    """A RIG'S DIGEST OF A LINE'S BUILT CANDLES BEFORE `at` (the rigs may build series; the product never does for a line's key): the series
    `n` at `z` built to `at`, its candles begun before it - start, end, every value column - and each one's seen capped (timeline.seen_through).
    What line_id was before it read the records (a stage kept with it is made again: R3), and what the records' key is held against (R6)."""
    import timeline as TL
    s_ = TL._Series(TL.WithLines(source), n, z, XT.Calendar.xnys())
    on, seen = TL.seen_through(s_, at)
    h = hashlib.blake2b(digest_size=16)
    for f in sorted(s_.cols):
        if f not in ("seen", "ok"):
            h.update(f.encode("utf-8"))
            h.update(np.ascontiguousarray(s_.cols[f][on]).tobytes())
    h.update(seen.tobytes())
    return h.hexdigest()


def _rig_records_id(source, n, z, at):
    """A RIG'S DIGEST OF WHAT A LINE'S RECORDS HOLD BEFORE `at`, ALL OF THEM AT ONCE (timeline.records_read - the oracle every record's own
    answer holds to): what line_id was before each record answered for itself (a stage kept with it is made again: R3)."""
    import candles as C
    import timeline as TL
    return C.read_id(*TL.records_read(source, n, z, XT.Calendar.xnys(), at))


def _world_sizes_once_selftest(chk):
    """THE WORLD'S SIZES ARE READ ONCE PER MAKING (world.sizes_held through making_memo): every piece's line key (line_id -> rank.records)
    asks them, and a making of N pieces looks at the folders and cubes once - counted by the read itself (world._sizes_held_now), here
    replaced by a counter: forty asks inside one making, forty outside any, two makings one after the other."""
    import world as W
    import kept as K_                                            # the module world asks (this file run as a rig is __main__, a second copy)
    holding = K_.holding
    was, n = W._sizes_held_now, [0]

    def counted_read():
        n[0] += 1
        return {"name": ["1D"], "cube": [], "laying": []}
    W._sizes_held_now = counted_read
    try:
        with holding():
            inside = [W.sizes_held() for _ in range(40)]
        in_one = n[0]
        for _ in range(40):
            W.sizes_held()
        outside = n[0] - in_one
        for _ in range(2):
            with holding():
                W.sizes_held()
                W.sizes_held()
        two = n[0] - in_one - outside
    finally:
        W._sizes_held_now = was
    chk("THE WORLD'S SIZES ARE READ ONCE PER MAKING: forty pieces' asks in one making read them once (one fact of the making, never one per piece), forty asks outside any making forty times, two makings twice",
        in_one == 1 and all(x is inside[0] for x in inside) and outside == 40 and two == 2, (in_one, outside, two))


def _rig_line_records_selftest(chk):
    """R6 - A LINE'S KEY IS ITS RECORDS' (kept.line_id over timeline.records_read), HELD AGAINST ITS BUILT CANDLES (_rig_built_id): a line L
    as a vendor answered it (timeline.rig_asked_rows: every field, a trading day without a candle) and as a line kept in memory exact to its
    size (candles.LineRecord), read at one trading day and at a week, at a session's close and at the start of a trading day. SAFETY: every
    mutation before the cut - each field of a stored candle of an earlier candle and of the candle holding the moment, one removed, one
    inserted on the day without a candle, how far the data is seen moved below the cap - moves the id, and wherever the built candles move
    the id moves. STABILITY: a stored candle of a later candle changed, candles added after, the seen moved past the cap move neither.
    FINER: where the id moves and the candles do not, counted."""
    import random
    import timeline as TL
    import candles as C
    cal = XT.Calendar.xnys()
    day, week = XT.size_named(1, "day"), XT.size_named(1, "week")
    k0 = cal.index("2024-01-02")
    labels = cal.dates[k0:k0 + 80]
    rng = random.Random(11)
    base = []
    px = 100.0
    for lb in labels:
        o = px * (1 + rng.gauss(0, 0.006))
        c = o * (1 + rng.gauss(0, 0.018))
        base.append({"date": lb, "o": o, "h": max(o, c) * 1.003, "l": min(o, c) * 0.997, "c": c, "v": 1000.0 + rng.randrange(500), "vw": (o + c) / 2, "n": 50.0 + rng.randrange(50)})
        px = c
    gap = 30                                                     # a trading day the line did not trade
    rows0 = [r for i_, r in enumerate(base) if i_ != gap]
    hold_to = labels[59]
    span_of = lambda i_: XT.stretch(cal, labels[i_], labels[i_])
    late = span_of(70)[1]                                        # the vendor asked after every day it holds: each seen whole

    def asked_src(rows, asked=late, through=hold_to):
        return TL.TapeSource.of_records({"L": [TL.rig_asked_rows(day, [r for r in rows if r["date"] <= through], asked, through)]})

    def exact_src(rows, asked=None, through=hold_to):
        got = C.Rows.of(day, [r for r in rows if r["date"] <= through], cal).cols

        def make(t0, t1):
            on = (got["start"] >= t0) & (got["start"] < t1)
            return {f: v[on] for f, v in got.items()}
        return TL.TapeSource.of_records({"L": [C.LineRecord(day, make, cal, int(got["start"][0]), exact=True)]})
    moved = lambda rows, i_, f, by: [dict(r, **{f: r[f] * by + (1.0 if f == "n" else 0.0)}) if r["date"] == labels[i_] else r for r in rows]
    finer, bad, said = [], [], []
    for kind, mk in (("as asked", asked_src), ("exact", exact_src)):
        for z in ((day, week) if kind == "as asked" else (day,)):
            for where, at in (("at a session's close", int(XT.parts_at(cal, span_of(40)[0])[2])), ("at the start of a trading day", span_of(40)[0])):
                ref = mk(rows0)
                b0, i0 = _rig_built_id(ref, "L", z, at), line_id(ref, "L", z, at)
                held_at = XT.span(cal, at - 1, z)                          # the candle holding the last moment before `at`
                after_i = next(j for j in range(len(labels)) if span_of(j)[0] >= held_at[1])
                inside = [j for j in range(len(labels)) if span_of(j)[0] < held_at[1] and span_of(j)[1] > held_at[0] and j != gap]
                before = [("a field %s of an earlier candle" % f, mk(moved(rows0, 12, f, 1.01))) for f in ("o", "h", "l", "c", "v", "vw", "n")]
                before += [("a field %s of the candle holding the moment (day %d)" % (f, j), mk(moved(rows0, j, f, 1.01))) for f in ("o", "c", "n") for j in inside]
                before += [("one removed", mk([r for r in rows0 if r["date"] != labels[12]])), ("one inserted on the day without one", mk(sorted(rows0 + [base[gap]], key=lambda r: r["date"])))]
                if kind == "as asked":
                    before.append(("the seen moved below the cap", mk(rows0, asked=at - 3600 * 10 ** 9)))
                after = [("a field %s of a later candle" % f, mk(moved(rows0, after_i + 2, f, 1.01))) for f in ("o", "c", "n")]
                after += [("candles added after", mk(rows0, through=labels[66]))]
                if kind == "as asked":
                    after += [("the seen moved past the cap", mk(rows0, asked=at + 3600 * 10 ** 9)), ("...and further past it", mk(rows0, asked=at + 5 * 3600 * 10 ** 9))]
                for what, s_ in before:
                    b_, i_ = _rig_built_id(s_, "L", z, at) != b0, line_id(s_, "L", z, at) != i0
                    said.append((kind, z, where, what, b_, i_))
                    if not i_ or (z == day and not b_):
                        bad.append(("before", kind, z, where, what, b_, i_))
                    if i_ and not b_:
                        finer.append((kind, z, where, what))
                for what, s_ in after:
                    b_, i_ = _rig_built_id(s_, "L", z, at) != b0, line_id(s_, "L", z, at) != i0
                    said.append((kind, z, where, what, b_, i_))
                    if b_ or i_:
                        bad.append(("after", kind, z, where, what, b_, i_))
    chk("R6 A LINE'S KEY IS ITS RECORDS', HELD AGAINST ITS BUILT CANDLES over %d mutations (a line as the vendor answered it at a trading day and a week, one exact to its size; at a session's close and at the start of a trading day): every mutation before the cut moves the key, at a trading day the candles too; "
        "none after it moves either; never candles moved and the key not; finer where the candles stand %d times (%s)" % (len(said), len(finer), sorted({w_ for _k, _z, _w, w_ in finer})[:4]),
        not bad and not any(b_ and not i_ for *_x, b_, i_ in said) and len(said) > 60, bad[:6])
    # THE TABLES' LINES: a rank in a set and a breadth, their records made as the product makes them (rank.record, breadth.record) over a hand world
    # stepped by the one table (facts.table over world.hand): what a run read of each is what its table read (facts.read_through)
    _rig_table_lines(chk, cal, day, labels, base, rows0, gap, hold_to, span_of, moved)


def _rig_hand_world(cal, day, labels, cols_of, member=None):
    """A WORLD OF HAND CANDLES ON THE CALENDAR'S OWN SLOTS (world.hand) for the tables' rigs, and the patches that make it the world a
    table reads (the world's first moment, how far it is laid, the market's reply): -> (the maker, a context that puts it in place)."""
    import contextlib
    import candles as C
    import dataset_query as dq
    import breadth as BR
    import facts as F
    import rank as RK
    import world as W
    one = C.Rows.of(day, [{"date": lb, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0, "vw": 1.0, "n": 1.0} for lb in labels], cal).cols
    st_, en_ = one["start"], one["end"]
    names = sorted(cols_of)
    cols = {f: np.vstack([np.asarray(cols_of[t][f], dtype=np.float64) for t in names]) for f in ("o", "h", "l", "c", "v", "vw", "n")}
    mem = np.ones((len(names), len(labels)), dtype=bool) if member is None else np.vstack([np.asarray(member.get(t, np.ones(len(labels))), dtype=bool) for t in names])
    mk = W.hand(names, st_, en_, cols, mem, size=day)

    @contextlib.contextmanager
    def placed():
        was = (dq._load, W.laid_through, C.known_by, RK.MATRIX, BR.MATRIX)
        dq._load = lambda: {"matrix": {"starts": st_[:1]}, "mtime": "a hand world"}
        W.laid_through = lambda ds_, size_: int(en_[-1])
        C.known_by = lambda t: (int(t), "the hand world's reply")
        RK.MATRIX = BR.MATRIX = mk
        for memo_ in (F._TABLES, F._FINAL, RK._TABLES, BR._LINES):
            memo_.clear()
        try:
            yield mk
        finally:
            dq._load, W.laid_through, C.known_by, RK.MATRIX, BR.MATRIX = was
            for memo_ in (F._TABLES, F._FINAL, RK._TABLES, BR._LINES):
                memo_.clear()
    return st_, en_, placed


def _rig_values_id(source, n, z, at):
    """THE TIP'S KEY OF A LINE (before a table's line answered by what its table read): every record's candles over the one cut, digested
    (candles.Record.reads, the cover's) - a stage kept with it is made again (R3)."""
    import candles as C
    import timeline as TL
    cal = XT.Calendar.xnys()
    src = TL.lines_of(source)
    cut = TL.Cut(src, n, z, cal, at)
    return "+".join(str(C.Record.reads(r, cut)) for r in src.records(n) if C.serves(r, z, cal))


def _rig_table_lines(chk, cal, day, labels, base, rows0, gap, hold_to, span_of, moved):
    """R6 OVER A TABLE'S LINE: a rank in a set and a breadth, made as the product makes them (rank.record, breadth.record) over a hand world
    stepped by the one table. SAFETY: every mutation of a cell or a membership before the cut moves the key, and wherever the built candles
    move the key moves; a change after the cut moves neither. Two specs over one set differ. A maker whose table looks ahead (a value at a
    slot made of the next slot's cell) is caught: its candles move where its key does not. ONE READ PER (TABLE, MOMENT) in a making, whatever
    the names. A line whose maker cannot say what its table read is its candles' own digest, the cover's (Record.reads). R3: a stage kept with
    the tip's key (its candles' digest) falls as 'a line L' once, by itself."""
    import candles as C
    import facts as F
    import rank as RK
    import breadth as BR
    import timeline as TL
    import world as W
    first_ = int(C.Rows.of(day, rows0[:1], cal).cols["start"][0])
    others = {"X": 1.004, "Y": 0.996}

    def cols_of(rows, through=hold_to, x_moved=None):
        by = {r["date"]: r for r in rows if r["date"] <= through}
        out = {"L": {f: [by[lb][f] if lb in by else np.nan for lb in labels] for f in ("o", "h", "l", "c", "v", "vw", "n")}}
        for t, k_ in others.items():
            out[t] = {f: [r[f] * (k_ if f in ("o", "h", "l", "c", "vw") else 1.0) for r in base] for f in ("o", "h", "l", "c", "v", "vw", "n")}
        if x_moved is not None:
            out["X"]["c"][x_moved] *= 1.01
            out["X"]["vw"][x_moved] *= 1.01
        return out

    def out_of(t, j):
        m_ = np.ones(len(labels), dtype=bool)
        m_[j] = False
        return {t: m_}

    def rec_of(what, spec=None):
        if what == "rank":
            return RK.record(spec or "rank~usp500(sma:2(dollars))", "L", day, first_)
        return BR.record(spec or "breadth:2~usp500", day, first_)

    def key(what, at, cols, member=None, spec=None, keys=line_id):
        placed = _rig_hand_world(cal, day, labels, cols, member)[2]
        with placed():
            s_ = TL.TapeSource.of_records({"L": [rec_of(what, spec)]})
            return _rig_built_id(s_, "L", day, at), keys(s_, "L", day, at)
    moments = (("at a session's close", int(XT.parts_at(cal, span_of(40)[0])[2])), ("at the start of a trading day", span_of(40)[0]),
               ("inside a session", int(XT.parts_at(cal, span_of(40)[0])[1]) + 150 * 60 * 10 ** 9))
    tbad, tsaid = [], []
    for what in ("rank", "breadth"):
        for where, at in moments:
            b0, i0 = key(what, at, cols_of(rows0))
            held_at = XT.span(cal, at - 1, day)
            j_in = next(j for j in range(len(labels)) if span_of(j)[1] > held_at[0])        # the candle holding the last moment before the cut
            before = [("a close of an earlier candle", cols_of(moved(rows0, 12, "c", 1.01)), None), ("the close of the candle holding the moment", cols_of(moved(rows0, j_in, "c", 1.01)), None),
                      ("one removed", cols_of([r for r in rows0 if r["date"] != labels[12]]), None), ("one inserted on the day without one", cols_of(sorted(rows0 + [base[gap]], key=lambda r: r["date"])), None),
                      ("another member's close of an earlier candle", cols_of(rows0, x_moved=12), None), ("another member's close of the candle holding the moment", cols_of(rows0, x_moved=j_in), None),
                      ("another member out of the set at an earlier candle", cols_of(rows0), out_of("X", 12)), ("the line's name out of the set at an earlier candle", cols_of(rows0), out_of("L", 12))]
            after = [("a close of a later candle", cols_of(moved(rows0, j_in + 3, "c", 1.01)), None), ("another member's close of a later candle", cols_of(rows0, x_moved=j_in + 1), None),
                     ("another member out of the set at a later candle", cols_of(rows0), out_of("X", j_in + 1)), ("candles added after", cols_of(rows0, through=labels[66]), None)]
            for what_, cols, mem in before:
                b_, i_ = (x != y for x, y in zip(key(what, at, cols, mem), (b0, i0)))
                tsaid.append((what, where, what_, b_, i_))
                if not i_:
                    tbad.append(("before", what, where, what_, b_, i_))
            for what_, cols, mem in after:
                b_, i_ = (x != y for x, y in zip(key(what, at, cols, mem), (b0, i0)))
                tsaid.append((what, where, what_, b_, i_))
                if b_ or i_:
                    tbad.append(("after", what, where, what_, b_, i_))
    moved_ = sum(1 for *_x, b_, i_ in tsaid if b_)
    at_c = moments[0][1]
    specs_differ = key("rank", at_c, cols_of(rows0))[1] != key("rank", at_c, cols_of(rows0), spec="rank~usp500(sma:3(dollars))")[1] and key("breadth", at_c, cols_of(rows0))[1] != key("breadth", at_c, cols_of(rows0), spec="breadth:3~usp500")[1]
    chk("R6 ...A RANK IN A SET AND A BREADTH, their records as the product makes them over a hand world stepped by the one table (%d mutations at a session's close, a day's start and inside a session; %d moved their candles): "
        "the key is what the table read - every cell or membership before the cut moves it (coarser than the values: another member's moves it too), never candles moved and the key not, nothing after the cut moves either; two specs over one set differ" % (len(tsaid), moved_),
        not tbad and moved_ >= 8 and not any(b_ and not i_ for *_x, b_, i_ in tsaid) and specs_differ, (tbad[:4], specs_differ))
    # a maker whose table looks ahead: caught
    real_stepped = F._stepped

    def peek(M_, spec_, start=None, begin=None, stop=None):
        c_ = np.asarray(M_.vals("c", 0, M_.m, masked=False), dtype=np.float64)
        return np.concatenate([c_[:, 1:], np.full((M_.n, 1), np.nan)], axis=1), [None] * M_.n
    F._stepped = peek
    try:
        at_p = moments[0][1]
        j_p = next(j for j in range(len(labels)) if span_of(j)[1] > XT.span(cal, at_p - 1, day)[0])
        b0, i0 = key("rank", at_p, cols_of(rows0))
        b1, i1 = key("rank", at_p, cols_of(moved(rows0, j_p + 1, "c", 1.3)))
    finally:
        F._stepped = real_stepped
    chk("R6 ...A TABLE THAT LOOKS AHEAD IS CAUGHT: its value at the candle holding the cut made of the next candle's close - that close moved after the cut moves its candles, never its key (the rig's red)",
        b0 != b1 and i0 == i1, (b0 != b1, i0 == i1))
    # one read per (table, moment) in a making, whatever the names
    names = ["N%03d" % i for i in range(690)]
    rng = np.random.default_rng(5)
    many = {t: {f: list(100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(labels))))) if f != "v" else list(rng.uniform(1e5, 1e6, len(labels))) for f in ("o", "h", "l", "c", "v", "vw", "n")} for t in names}
    reads, real_set = [], W.set_id

    def counted_set(M_, k=None):
        reads.append(1)
        return real_set(M_, k)
    placed = _rig_hand_world(cal, day, labels, many)[2]
    import kept as KP_                                                 # the module the product imports (this file may run as __main__): its making's memo
    W.set_id = counted_set
    try:
        with placed():
            src_ = TL.TapeSource.of_records({t: [RK.record("rank~usp500(sma:2(dollars))", t, day, first_)] for t in names} | {"B": [BR.record("breadth:2~usp500", day, first_)]})
            with KP_.holding():
                ids_r = {t: line_id(src_, t, day, at_c) for t in names}
                n_rank = len(reads)
                line_id(src_, "B", day, at_c)
                n_both = len(reads)
                ids_again = {t: line_id(src_, t, day, at_c) for t in names}
            fresh = line_id(src_, "N000", day, at_c)
    finally:
        W.set_id = real_set
    chk("ONE READ PER TABLE AND MOMENT IN A MAKING: 690 names' ranks at one moment read their table's identity %d time(s), a breadth's two tables then %d more, all asked again %d more; each name its own key, the same outside the making"
        % (n_rank, n_both - n_rank, len(reads) - n_both - 1),
        n_rank == 1 and n_both - n_rank == 2 and len(reads) == n_both + 1 and ids_again == ids_r and len(set(ids_r.values())) == len(names) and fresh == ids_r["N000"], (n_rank, n_both, len(reads)))
    # a maker that cannot say what its table read: its candles' digest, the cover's
    got = C.Rows.of(day, [r for r in rows0 if r["date"] <= hold_to], cal).cols
    plain = C.LineRecord(day, lambda t0, t1: {f: v[(got["start"] >= t0) & (got["start"] < t1)] for f, v in got.items()}, cal, int(got["start"][0]), exact=True)
    s_p = TL.TapeSource.of_records({"L": [plain]})
    agree = [plain.reads(TL.Cut(s_p, "L", day, cal, at)) == C.Record.reads(plain, TL.Cut(s_p, "L", day, cal, at)) for _w, at in moments]
    chk("...A LINE WHOSE MAKER CANNOT SAY WHAT ITS TABLE READ is its candles' own digest, byte for byte the cover's over the record (%d moments)" % len(agree), all(agree), agree)
    _rig_table_r3(chk, cal, day, first_)


def _rig_table_r3(chk, cal, day, first_):
    """R3 OVER A TABLE'S LINE: a piece whose rule reads a rank (L, made by rank.record over a hand world on the tape's days), kept with the
    tip's key (its candles' digest), falls as 'a line L' at every stage once, by itself, and is made again; asked again only the tail."""
    import scratch
    import rank as RK
    import rule_strategy as RS
    import simulate as S
    import timeline as TL
    _cal, size, days, tape, rule = _rig_door_tape()
    labels = [d["date"] for d in days]
    rng = np.random.default_rng(9)
    cols = {t: {f: list(100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(labels))))) if f != "v" else list(rng.uniform(1e5, 1e6, len(labels))) for f in ("o", "h", "l", "c", "v", "vw", "n")} for t in ("L", "X", "Y")}
    placed = _rig_hand_world(cal, size, labels, cols)[2]
    end_of = lambda i_: XT.stretch(cal, days[i_]["date"], days[i_]["date"])[1]
    first, reach = XT.stretch(cal, days[0]["date"], None)[0], XT.stretch(cal, days[240]["date"], None)[0]
    read_id = lambda t_: ("the rule's reads", int(t_))
    made = []

    def make():
        made.append(1)
        return S.Run(RS.Rule("T", rule, size), ["T"], cal)
    with placed(), scratch.block() as td:
        root = Path(td) / "runs"
        src = TL.TapeSource.of_records({"T": tape.records("T"), "L": [RK.record("rank~usp500(sma:2(dollars))", "L", size, int(XT.stretch(cal, days[0]["date"], None)[0]))]})

        def ask():
            t_ = tally()
            r_ = piece(("door", "R3t"), make, _RigCut(src, cal, end_of(250)), first, reach, read_id, root=root)
            _WRITER.flush()
            return r_, {"made": t_["made"], "decisions": t_["decisions stepped"], "fell": dict(t_["stages fell"])}
        _r, a0 = ask()
        _r, a1 = ask()
        old_ = load(("door", "R3t"), root)
        lined = [st for st in old_["stages"] if ("L", size) in st["lines"]]
        put(("door", "R3t"), dict(old_, stages=[dict(st, lines={k_: _rig_values_id(_RigCut(src, cal, end_of(250)), k_[0], k_[1], st["at"]) for k_ in st["lines"]}) for st in old_["stages"]]), root)
        _WRITER.flush()
        _r, a2 = ask()
        _r, a3 = ask()
    chk("R3 ...A STAGE KEPT WITH THE TIP'S KEY OF A TABLE'S LINE (its candles' digest) FALLS BY ITSELF: a rank read by the rule, made whole once and asked again (the tail, %d decisions); its %d stages rekeyed with the tip's key each fall as 'a line L' (%d), the run made again (%d); asked again only the tail, nothing falls"
        % (a1["decisions"], len(lined), a2["fell"].get("a line L", 0), a2["made"]),
        a0["made"] == 1 and a1["made"] == 0 and not any(w_.startswith("a line") for w_ in a1["fell"]) and len(lined) >= 3 and a2["fell"].get("a line L", 0) == len(lined) == len(old_["stages"]) and a2["made"] == 1
        and a3["made"] == 0 and a3["decisions"] == a1["decisions"] and not any(w_.startswith("a line") for w_ in a3["fell"]), (a0, a1, a2, a3, len(lined)))


def _rig_reply_bytes(run, source):
    """WHAT A RUN ANSWERS, AS BYTES (the door's rigs): its result's fills, halt and count of decisions as the reply says them
    (candle_strategy.said), its last decision and what its strategy drew - a run continued from a stage and one made whole compare here, never by
    their pickles (which carry how their objects were shared, not what they say)."""
    import candle_strategy as CS
    d = CS.said(run, source)
    res = d["result"]
    return json.dumps({"fills": res.fills, "halted": res.halted, "decisions": res.decisions, "prev": run.prev, "drawn": d["fills"], "cols": d["cols"]},
                      sort_keys=True, default=repr).encode("utf-8")


class _RigCut:
    """A tape seen as the live data at a cut: its latest moment the cut (a piece's ask over a chart's view)."""

    def __new__(cls, src, cal, cut):
        import timeline as TL

        class Live(TL.Truncated):
            def latest(self):
                return self._cut
        return Live(src, cal, cut)


_RIG_DOOR_CHILD = r"""
import hashlib, json, os, sys, time
sys.path.insert(0, {lib!r})
from pathlib import Path
import derivations as D, kept as KP, simulate as S, rule_strategy as RS, exchange_time as XT
here, root, name = Path({here!r}), Path({root!r}), {name!r}
cal, size, days, src, rule = KP._rig_door_tape()
if name == "line":
    print("OUT " + json.dumps({{"id": KP.line_id(src, "L", size, {at!r})}}), flush=True)
    sys.exit(0)
(here / ("pid." + name)).write_text(KP._me())                 # the process as its want names it (paths.kept_want)
def make():
    while not (here / "go").exists():
        time.sleep(0.01)
    return S.Run(RS.Rule("T", rule, size), ["T"], cal)
t_ = KP.tally()
r = KP.piece(("door", "T"), make, KP._RigCut(src, cal, {cut!r}), {first!r}, {reach!r}, lambda t: ("the rule's reads", int(t)), root=root)
print("OUT " + json.dumps({{"pid": os.getpid(), "sha": hashlib.sha256(KP._rig_reply_bytes(r, KP._RigCut(src, cal, {cut!r}))).hexdigest(), "made": t_["made"], "continued": t_["continued"], "decisions": t_["decisions stepped"]}}), flush=True)
"""


def _rig_door_selftest(chk):
    """ONE DOOR FOR EVERY RUN OF A RULE, landing A: the stages lie at the laid end's set whatever an ask's end (R2); a line a run read is
    keyed by what was read of it (R3); a piece that must keep its stages is made once - in two processes, in two threads - and a cancel
    ends only its own wait (R5); a wait under a loop that counts leaves the loop's number."""
    import json as _json
    import subprocess
    import scratch
    import derivations as D
    import rule_strategy as RS
    import simulate as S
    calls = {"put": 0, "one": 0}
    real_put, real_one = put, one

    def counting_put(*a_, **k_):
        calls["put"] += 1
        return real_put(*a_, **k_)

    def counting_one(*a_, **k_):
        calls["one"] += 1
        return real_one(*a_, **k_)
    globals()["put"], globals()["one"] = counting_put, counting_one
    cal, size, days, src, rule = _rig_door_tape()
    end_of = lambda i_: XT.stretch(cal, days[i_]["date"], days[i_]["date"])[1]
    start_of = lambda i_: XT.stretch(cal, days[i_]["date"], None)[0]
    first, reach = start_of(0), start_of(240)
    made = []

    def make():
        made.append(1)
        return S.Run(RS.Rule("T", rule, size), ["T"], cal)
    read_id = lambda t_: ("the rule's reads", int(t_))           # what the rule read of the world: nothing moves it here; its lines are the tape's
    rb = lambda r_, src_, cut_: _rig_reply_bytes(r_, _RigCut(src_, cal, cut_))

    def whole(src_, cut):
        r_ = make()
        made.pop()
        r_.go(_RigCut(src_, cal, cut))
        return r_

    def ask(key, i_or_cut, src_=None, reach_=None):
        cut = end_of(i_or_cut) if i_or_cut < 10 ** 6 else i_or_cut
        c0 = dict(calls)
        t_ = tally()
        r_ = piece(("door", key), make, _RigCut(src_ or src, cal, cut), first, reach if reach_ is None else reach_, read_id, root=root)
        _WRITER.flush()
        return r_, {"made": t_["made"], "decisions": t_["decisions stepped"], "puts": calls["put"] - c0["put"], "locks": calls["one"] - c0["one"], "fell": dict(t_["stages fell"])}
    stages_of = lambda key: [(st["at"], st["for"]) for st in load(("door", key), root)["stages"]]
    try:
        with scratch.block() as td:
            root = Path(td) / "runs"
            # R2 - THE STAGES SWING NO MORE
            r1, a1 = ask("R2", 250)
            r1b, a1b = ask("R2", 250)                                  # asked again: the tail alone
            kept1 = stages_of("R2")
            r2, a2 = ask("R2", 200)                                     # a view panned back
            kept2 = stages_of("R2")
            r3, a3 = ask("R2", 250)                                     # and forward again
            chk("R2 A PANNED-BACK ASK KEEPS THE LATER STAGES: made whole once (%d decisions, one put, one making); panned back to day 200 it writes nothing and takes no lock, the stages past it as they were; forward again it steps only the tail (%d decisions, as the ask repeated at once: %d), nothing written, no lock"
                % (a1["decisions"], a3["decisions"], a1b["decisions"]),
                a1["made"] == 1 and a1["puts"] == 1 and a1["locks"] == 1 and len(kept1) >= 6 and a2["made"] == 0 and a2["puts"] == 0 and a2["locks"] == 0 and kept2 == kept1
                and any(at_ > end_of(200) for at_, _f in kept2) and a3["made"] == 0 and a3["puts"] == 0 and a3["locks"] == 0 and a3["decisions"] == a1b["decisions"] < a1["decisions"],
                (a1, a1b, a2, a3, len(kept1), kept1 == kept2))
            r4, a4 = ask("R2", 250, reach_=reach + 60 * 10 ** 9)        # the laid end a minute on, no decision in that minute
            kept4 = stages_of("R2")
            r5, a5 = ask("R2", 250, reach_=reach + 60 * 10 ** 9)
            chk("R2 ...A STAGE REACHED AGAIN WITH NO DECISION SINCE STANDS FOR THE LATER MOMENT: the laid end a minute on, the newest stage at the same decision stands for it, nothing stepped but the tail, put once; asked again nothing written and no lock",
                a4["made"] == 0 and a4["puts"] == 1 and a4["locks"] == 1 and kept4[-1][0] == kept1[-1][0] and kept4[-1][1] > kept1[-1][1]
                and a5["puts"] == 0 and a5["locks"] == 0 and a5["made"] == 0, (a4, a5, kept1[-2:], kept4[-2:]))
            byte_eq, n_cuts = [], 0
            for at_, for_ in kept4:
                for cut in (at_, for_):
                    r_c, a_c = ask("R2", cut, reach_=reach + 60 * 10 ** 9)
                    byte_eq.append(rb(r_c, src, cut) == rb(whole(src, cut), src, cut) and a_c["puts"] == 0 and a_c["made"] == 0)
                    n_cuts += 1
            chk("R2 ...A REPLY CONTINUED FROM STAGES IS THE ONE MADE WHOLE FROM THE FIRST CANDLE, BYTE FOR BYTE, at every stage cut the tape reaches (%d cuts: each stage's decision and the moment it stands for), nothing written" % n_cuts,
                all(byte_eq) and rb(r3, src, end_of(250)) == rb(whole(src, end_of(250)), src, end_of(250)) and rb(r1, src, end_of(250)) == rb(r3, src, end_of(250)), byte_eq)
            # R3 - A LINE IS KEYED BY WHAT WAS READ OF IT
            made.clear()
            ask("R3", 250)
            ask("R3c", 250)
            newest = load(("door", "R3"), root)["stages"][-1]
            k_after = next(k_ for k_ in range(len(days)) if start_of(k_) > newest["at"])
            k_before = next(k_ for k_ in range(len(days) - 1, -1, -1) if end_of(k_) < newest["at"] - (newest["at"] - load(("door", "R3"), root)["stages"][-2]["at"]) // 2)
            src_after = _rig_door_tape(moved=k_after)[3]
            r_a, b_a = ask("R3", 250, src_=src_after)
            _r, b_c = ask("R3c", 250)                                    # its twin, nothing moved: the tail
            src_before = _rig_door_tape(moved=k_before)[3]
            r_b, b_b = ask("R3", 250, src_=src_before)
            src_more = _rig_door_tape(n=320)[3]
            _r, b_m = ask("R3c", 250, src_=src_more)
            whys = b_b["fell"]
            chk("R3 A SERVED LINE MOVED AFTER THE NEWEST STAGE LEAVES IT STANDING: only the tail stepped (%d, as its twin %d), fills the whole run's on the moved tape" % (b_a["decisions"], b_c["decisions"]),
                b_a["made"] == 0 and b_a["decisions"] == b_c["decisions"] and rb(r_a, src_after, end_of(250)) == rb(whole(src_after, end_of(250)), src_after, end_of(250)), (b_a, b_c))
            chk("R3 ...MOVED BEFORE IT, the run re-steps from the stage before the moved candle (%d decisions, nothing made), the whole run's on the moved tape byte for byte; the fall counted with its why %s" % (b_b["decisions"], whys),
                b_b["made"] == 0 and b_b["decisions"] > b_c["decisions"] and rb(r_b, src_before, end_of(250)) == rb(whole(src_before, end_of(250)), src_before, end_of(250)) and whys.get("a line L", 0) >= 1, (b_b, whys))
            chk("R3 ...A NEW CANDLE OF THE LINE PAST THE STAGE MOVES NOTHING: the tail alone", b_m["made"] == 0 and b_m["decisions"] == b_c["decisions"] and not any(w_.startswith("a line") for w_ in b_m["fell"]), b_m)
            at_l = int(newest["at"])
            mine = line_id(src, "L", size, at_l)
            lib = str(Path(__file__).resolve().parent)
            code = _RIG_DOOR_CHILD.format(lib=lib, here=td, root=str(root), name="line", at=at_l, cut=0, first=first, reach=reach)
            o_ = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
            theirs = [ln_ for ln_ in o_.stdout.splitlines() if ln_.startswith("OUT ")]
            chk("R3 ...A LINE'S DIGEST IS ONE IN TWO PROCESSES: made here and in a process of its own, equal; equal on the tape with a candle moved after it and with new candles, other with one moved before",
                bool(theirs) and _json.loads(theirs[-1][4:])["id"] == mine and line_id(src_after, "L", size, at_l) == mine and line_id(src_more, "L", size, at_l) == mine and line_id(src_before, "L", size, at_l) != mine,
                (theirs, o_.stderr[-400:]))
            import timeline as TL
            built, real_init = [], TL._Series.__init__

            def counting_init(self_, src_, name_, *a_, **k_):
                built.append(name_)
                return real_init(self_, src_, name_, *a_, **k_)
            entry_ = load(("door", "R3c"), root)
            TL._Series.__init__ = counting_init
            try:
                i_, fell_ = _standing(entry_, end_of(250), read_id, _RigCut(src, cal, end_of(250)), None)
            finally:
                TL._Series.__init__ = real_init
            chk("R3 ...A STAGE'S LINES ARE CHECKED BUILDING NO SERIES: the newest of %d kept stages, each holding line L, stands, checked from the tape's records alone - %d series built (%s)" % (len(entry_["stages"]), len(built), sorted(set(map(str, built)))),
                i_ == len(entry_["stages"]) - 1 and all(("L", size) in st["lines"] for st in entry_["stages"]) and not built, (i_, fell_, built[:5]))
            ask("R3o", 250)
            old_ = load(("door", "R3o"), root)
            put(("door", "R3o"), dict(old_, stages=[dict(st, lines={k_: _rig_built_id(src, k_[0], k_[1], st["at"]) for k_ in st["lines"]}) for st in old_["stages"]]), root)
            _WRITER.flush()
            r_o, b_o = ask("R3o", 250)
            chk("R3 ...A STAGE KEPT WITH A LINE'S OLD KEY (the digest of its built candles) IS MADE AGAIN BY ITSELF: every such stage falls as 'a line L' (%d), the run made from its first candle again (%d), its reply the whole run's; asked again only the tail" % (b_o["fell"].get("a line L", 0), b_o["made"]),
                b_o["fell"].get("a line L", 0) == len(old_["stages"]) and b_o["made"] == 1 and rb(r_o, src, end_of(250)) == rb(whole(src, end_of(250)), src, end_of(250))
                and ask("R3o", 250)[1]["decisions"] == b_c["decisions"], (b_o, len(old_["stages"])))
            old_ = load(("door", "R3o"), root)
            put(("door", "R3o"), dict(old_, stages=[dict(st, lines={k_: _rig_records_id(src, k_[0], k_[1], st["at"]) for k_ in st["lines"]}) for st in old_["stages"]]), root)
            _WRITER.flush()
            r_t, b_t = ask("R3o", 250)
            chk("R3 ...A STAGE KEPT WITH THE KEY BEFORE EACH RECORD ANSWERED FOR ITSELF (the digest of the records' read together) STANDS where the line is one record: the same fact, the same bytes - only the tail (%d, as its twin %d)" % (b_t["decisions"], b_c["decisions"]),
                not b_t["fell"] and b_t["made"] == 0 and b_t["decisions"] == b_c["decisions"] and rb(r_t, src, end_of(250)) == rb(whole(src, end_of(250)), src, end_of(250)), b_t)
        # R5 - ONE MAKING PER KEY: two processes
        with scratch.block() as td:
            root = Path(td) / "runs"
            lib = str(Path(__file__).resolve().parent)
            path = _path(("door", "T"), root)
            child = lambda nm: subprocess.Popen([sys.executable, "-c", _RIG_DOOR_CHILD.format(lib=lib, here=td, root=str(root), name=nm, at=0, cut=end_of(250), first=first, reach=reach)],
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            def until(cond, what):
                t0_ = time.time()
                while not cond():
                    if time.time() - t0_ > 30:
                        raise RuntimeError("the rig never saw " + what)
                    time.sleep(0.01)
            pa = child("a")
            try:
                until(lambda: fileio.held(_lock_path(path)), "a making, its lock held")
            except RuntimeError:                                         # a took no lock: b is asked all the same, and the check below says so
                pass
            pb = child("b")
            try:
                until(lambda: (Path(td) / "pid.b").exists() and _want_path(path, (Path(td) / "pid.b").read_text()).exists(), "b waiting (its want file)")
                b_waited = True
            except RuntimeError:                                         # b never waited on the key: the check below says so; a and b are let go all the same
                b_waited = False
            (Path(td) / "go").write_text("1")
            outs = []
            for p_ in (pa, pb):
                try:
                    o_, e_ = p_.communicate(timeout=300)
                except subprocess.TimeoutExpired:
                    p_.kill()
                    o_, e_ = p_.communicate()
                got = [ln_ for ln_ in o_.splitlines() if ln_.startswith("OUT ")]
                outs.append(_json.loads(got[-1][4:]) if got else {"error": e_[-600:]})
            oa, ob = outs
            chk("R5 TWO PROCESSES ASKING A PIECE THAT MUST KEEP ITS STAGES MAKE IT ONCE: one steps from the first candle (%s decisions), the other waits on the key's lock and continues from the stages written (%s); the same bytes" % (oa.get("decisions"), ob.get("decisions")),
                b_waited and oa.get("made") == 1 and ob.get("made") == 0 and ob.get("continued") == 1 and oa.get("sha") == ob.get("sha") and ob.get("decisions", 10 ** 9) < oa.get("decisions", 0), outs)
        # R5 - two threads; a cancel ends only its own wait; every asker cancelled ends the making
        with scratch.block() as td:
            root = Path(td) / "runs"
            gate = threading.Event()

            def make_g():
                made.append(1)
                gate.wait()
                return S.Run(RS.Rule("T", rule, size), ["T"], cal)
            res = {}

            def asker(job, key):
                D.bind(job)
                try:
                    r_ = piece(("door", key), make_g, _RigCut(src, cal, end_of(250)), first, reach, read_id, root=root)
                    res[job] = rb(r_, src, end_of(250))
                except D.JobCancelled as e:
                    res[job] = ("cancelled", e.after_ms())
                finally:
                    D._progdone(job)
            made.clear()
            c0 = dict(calls)
            ts = [threading.Thread(target=asker, args=(j_, "threads")) for j_ in ("t-a", "t-b", "t-c")]
            for t_ in ts:
                t_.start()
            k_t = ("piece", str(root), ("door", "threads"))
            t0_ = time.time()
            while not (k_t in _ONES and len(_ONES[k_t].askers) == 3) and time.time() - t0_ < 60:
                time.sleep(0.01)
            D.cancel_job("t-c")                                          # one asker cancelled while the making waits
            t0_ = time.time()
            while "t-c" not in res and time.time() - t0_ < 10:
                time.sleep(0.01)
            gate.set()
            for t_ in ts:
                t_.join()
            chk("R5 ...TWO THREADS THE SAME: one making, one put, the same bytes; a third asker cancelled answers at its cancel (%s ms) and the making goes on for the others"
                % (res.get("t-c")[1] if isinstance(res.get("t-c"), tuple) else None),
                len(made) == 1 and calls["put"] - c0["put"] == 1 and res.get("t-a") == res.get("t-b") and isinstance(res.get("t-a"), bytes) and res["t-a"] == rb(whole(src, end_of(250)), src, end_of(250))
                and isinstance(res.get("t-c"), tuple) and res["t-c"][1] < 500, (len(made), calls, {k_: (v_ if isinstance(v_, tuple) else len(v_)) for k_, v_ in res.items()}))
            gate.clear()
            made.clear()
            c0 = dict(calls)
            t_ = threading.Thread(target=asker, args=("u-a", "unwanted"))
            t_.start()
            k_u = ("piece", str(root), ("door", "unwanted"))
            t0_ = time.time()
            while not made and time.time() - t0_ < 60:
                time.sleep(0.01)
            D.cancel_job("u-a")                                          # its only asker cancelled before its first decision
            threading.Timer(1.0, gate.set).start()                       # the making let go a moment later (were the making the asker's own thread, the rig would not hang)
            t_.join()
            t0_ = time.time()
            while k_u in _ONES and time.time() - t0_ < 30:
                time.sleep(0.01)
            _WRITER.flush()
            chk("R5 ...EVERY ASKER CANCELLED BEFORE ITS FIRST DECISION, THE MAKING ENDS (kept.one's rule): at its next step, nothing crossed and nothing kept",
                isinstance(res.get("u-a"), tuple) and res["u-a"][1] < 500 and k_u not in _ONES and calls["put"] == c0["put"] and load(("door", "unwanted"), root) is None, (res.get("u-a"), calls, c0))
            # every asker cancelled part way through a whole run: the stages it crossed are kept
            gate.set()
            made.clear()
            c0 = dict(calls)
            real_step, at_cancel = _Making.step, []

            def cancelling_step(self_, done, total):
                if done == 150 and not at_cancel:                        # the pan moves on at the 150th decision: its only asker cancelled there
                    at_cancel.append(self_.prog)
                    D.cancel_job("p-a")
                return real_step(self_, done, total)
            _Making.step = cancelling_step
            try:
                t_ = threading.Thread(target=asker, args=("p-a", "part"))
                t_.start()
                t_.join()
            finally:
                _Making.step = real_step
            k_p = ("piece", str(root), ("door", "part"))
            t0_ = time.time()
            while k_p in _ONES and time.time() - t0_ < 30:
                time.sleep(0.01)
            _WRITER.flush()
            whole_r = whole(src, end_of(250))
            part = load(("door", "part"), root)
            at_150 = None
            if part:
                r_150 = make()
                made.pop()
                seen_m = []

                def to_150(k, n, T):
                    seen_m.append(T)
                    if k == 150:
                        raise Unwanted("rig")
                try:
                    r_150.go(_RigCut(src, cal, end_of(250)), progress=to_150)
                except Unwanted:
                    at_150 = seen_m[-1]                                  # the moment of the 150th decision: the making stopped before it
            crossed_only = bool(part) and at_150 is not None and all(st["at"] < at_150 and st["for"] < at_150 for st in part["stages"])
            put_at_cancel = calls["put"] - c0["put"]
            newest_part = part["stages"][-1] if part else None
            r_next, a_next = ask("part", 250)
            tail_from = whole_r.decisions - S.Run.loads(newest_part["run"]).decisions if newest_part else None
            chk("R5 ...EVERY ASKER CANCELLED PART WAY THROUGH A WHOLE RUN (at its 150th decision of %d): the making ends, the stages it crossed are kept (%d, put once, none at or past the cancel); the next ask continues from the newest of them, stepping exactly the tail from it (%s decisions), its reply the one made whole"
                % (whole_r.decisions, len(part["stages"]) if part else 0, a_next["decisions"]),
                isinstance(res.get("p-a"), tuple) and k_p not in _ONES and put_at_cancel == 1 and crossed_only and a_next["made"] == 0 and a_next["decisions"] == tail_from < whole_r.decisions
                and rb(r_next, src, end_of(250)) == rb(whole_r, src, end_of(250)), (res.get("p-a"), put_at_cancel, crossed_only, a_next, tail_from))
        # a wait under a loop that counts leaves the loop's number
        seen, stepped = [], threading.Event()

        def slow(step):
            for k_ in range(30):
                step(k_, 30)
                stepped.set()
                time.sleep(0.01)
            return "made"

        def counted_asker(job, count):
            D.bind(job)
            try:
                if count:
                    D.count(3, 10)
                one(("count rig", job), None, lambda: None, slow, "a rig's count")
            finally:
                seen.append((job, D.get_progress(job)))
                D._progdone(job)
        looks = {}
        for job, count in (("cnt-loop", True), ("cnt-bare", False)):
            stepped.clear()
            t_ = threading.Thread(target=counted_asker, args=(job, count))
            t_.start()
            stepped.wait(30)
            time.sleep(0.15)
            looks[job] = D.get_progress(job)
            t_.join()
        chk("A WAIT UNDER A LOOP THAT COUNTS LEAVES THE LOOP'S NUMBER: an ask whose loop counts 3 of 10 says 3 of 10 while it waits on a making; one with no count says the making's done of 30 (and the waiting process of the rig above says the maker's)",
            looks["cnt-loop"] is not None and (looks["cnt-loop"]["done"], looks["cnt-loop"]["total"]) == (3, 10) and looks["cnt-bare"] is not None and looks["cnt-bare"]["total"] == 30, looks)
    finally:
        globals()["put"], globals()["one"] = real_put, real_one


NOTHING_KEPT = "kept nothing: the world restated a cell while it was made"


def _moved_while_made_selftest(chk):
    """A WORLD THAT MOVES WHILE A RUN IS MADE (2026-12-16): a past cell laid again (a split, a correction) after a piece's run stepped and before
    its stages' identities were read, or in the middle of its stepping - through each channel a stage is keyed by: the rule's own reads
    (read_id), a line it read (line_id: its records answer from the world as it now stands), the world's answers (world.held_id); and the
    whole run's (go) through the world's. Right: a second ask never continues from a stage made over cells the world no longer holds - its
    fills are a run made whole over the new world."""
    import scratch
    import simulate as S
    import timeline as TL
    import rule_strategy as RS
    import dataset_query as dq
    import world as W
    import random
    cal = XT.Calendar.xnys()
    DAY = XT.size_named(1, "day")
    rng = random.Random(11)
    k0 = cal.index("2024-01-02")
    old, px = [], 100.0
    for d in cal.dates[k0:k0 + 300]:
        o = px * (1 + rng.gauss(0, 0.006))
        c = o * (1 + rng.gauss(0, 0.018))
        old.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, 0.006))), "l": min(o, c) * (1 - abs(rng.gauss(0, 0.006))), "c": c, "v": 1000})
        px = c
    new = [dict(x, **{f: x[f] * (0.7 if 20 <= i < 40 else 1.0) for f in ("o", "h", "l", "c")}) for i, x in enumerate(old)]   # days 20-39 laid again: a correction long before every stage
    tapes = {"old": TL.TapeSource({"T": [(DAY, old)]}), "new": TL.TapeSource({"T": [(DAY, new)]})}
    turn = {"buy": [{"when": {"src": "swingsclwig20:2", "what": "upturn"}, "exec": "next_open"}], "sell": [{"when": {"src": "swingsclwig20:2", "what": "downturn"}, "exec": "next_open"}]}
    make = lambda: [S.Run(RS.Rule("T", turn, DAY), ["T"], cal)]
    key = lambda r: [(f["t"], f["side"], round(f["price"], 9), f["qty"]) for f in r.books["T"].fills]
    end_of = lambda d: XT.stretch(cal, d, d)[1]
    at_of = lambda i_: XT.stretch(cal, old[i_]["date"], None)[0]
    cut = end_of(old[250]["date"])
    whole = {}
    for w_, s_ in tapes.items():
        r_ = make()[0]
        r_.go(TL.Truncated(s_, cal, cut))
        whole[w_] = key(r_)
    laid, cell_at = ["old"], at_of(20)                               # the world as it stands, and its moved cell's moment

    class Answering:                                                 # a record answering from the world as it stands at each read, as the world's readers do
        def __init__(self, name, i, how):
            self.name_, self.i, self.how = name, i, how

        def _r(self):
            return tapes[laid[0]].records(self.name_)[self.i]

        def __getattr__(self, a_):
            return getattr(self._r(), a_)

        def read(self, k0_, k1_, at=None):
            out = self._r().read(k0_, k1_, at)
            if len(out["start"]) and self.how == "a line":
                answered.line(self.name_, self.size, int(out["start"][0]), int(out["end"][-1]))
            if len(out["start"]) and self.how == "the world's answers":
                answered.world(self.name_, self.size, int(out["end"][-1]))
            return out

        def reads(self, cut_):
            return self._r().reads(cut_)

    class Moving(TL.Source):                                         # the world as it stands: its records the tape now laid
        def __init__(self, how):
            self.how = how

        def records(self, name):
            return [Answering(name, i, self.how) for i in range(len(tapes[laid[0]].records(name)))]

        def closes_only(self, name):
            return False

        def born(self, name):
            return None

        def ended(self, name):
            return None

    class Live(TL.Truncated):
        def latest(self):
            return self._cut

    def read_id(t):                                                  # the rule's own reads: its cells before t, as the world holds them now
        return ("the rule's cells", "laid again" if laid[0] == "new" and int(t) > cell_at else "as laid")

    def held_id(ds_, n_, z_, through_):                              # the world's digest of the cells through `through`, as it holds them now
        return b"laid again" if laid[0] == "new" and int(through_) > cell_at else b"as laid"
    orig_go = S.Run.go
    broken = {"began": False}
    owed_seen = []

    def lay(restates=True):                                          # a laying of the rig's cube, as the world's writers say it (world.restating)
        with W.restating(W.WORLD / "rig.json") as R_:
            owed_seen.append(R_.owed())
            if restates:
                if not broken["began"]:
                    R_.began()
                laid[0] = "new"

    def moving_go(when):
        def go_(self, source, end=None, keep_at=None, progress=None, stages=None):
            def told(k_, n_, T_):
                if when == "in the middle of its stepping" and T_ > at_of(150) and laid[0] == "old":
                    lay()
                if progress is not None:
                    progress(k_, n_, T_)
            out = orig_go(self, source, end, keep_at=keep_at, progress=told, stages=stages)
            if when == "after its stepping":
                lay()                                                # laid before the identities are read
            if when == "only adding candles":
                lay(restates=False)
            return out
        return go_

    def case(how, when, root_):
        """One making as a laying lands (when), then a second ask: (its fills are the whole run's over the world as it now stands, whether the
        first kept anything, the second's count)."""
        laid[0] = "old"
        if when == "before its making":
            lay()
        rid = read_id if how == "the rule's reads" else (lambda t_: ("the declared read", int(t_)))
        if how == "the whole run's world":
            ask = lambda: go(("moved", how, when), make, Live(Moving("the world's answers"), cal, cut), root=root_)[0]
        else:
            ask = lambda: piece(("moved", how, when), lambda: make()[0], Live(Moving(how), cal, cut), at_of(0), at_of(240), rid, root=root_)
        S.Run.go = orig_go if when == "before its making" else moving_go(when)
        t1 = tally()
        try:
            ask()
        finally:
            S.Run.go = orig_go
        _WRITER.flush()
        kept_ = load(("moved", how, when), root_) is not None
        t_ = tally()
        second = ask()
        _WRITER.flush()
        return key(second) == whole[laid[0]], kept_, t_, t1
    was = (W.held_id, dq._load, W.WORLD)
    said = []
    with scratch.block() as td_:
        W.held_id, dq._load, W.WORLD = held_id, (lambda: {}), Path(td_) / "world"
        W.WORLD.mkdir(parents=True)
        (W.WORLD / "rig.json").write_text("{}")                      # the rig's cube's json: a cube the world holds
        try:
            n_ = 0
            for how in ("the rule's reads", "a line", "the world's answers", "the whole run's world"):
                for when in ("before its making", "after its stepping", "in the middle of its stepping"):
                    n_ += 1
                    ok, kept_, t_, t1 = case(how, when, Path(td_) / ("runs%d" % n_))
                    said.append((how, when, ok, kept_))
                    chk("A WORLD THAT MOVES WHILE A RUN IS MADE, through %s, laid %s: the next ask is the run made whole over the new world%s" % (
                        how, when, " (the making kept nothing)" if when != "before its making" else ""),
                        ok and kept_ == (when == "before its making") and (when == "before its making") == (not t1["stages fell"].get(NOTHING_KEPT)),
                        (ok, kept_, t_["continued"], t_["made"], t1["stages fell"]))
            # A LAYING THAT ONLY ADDS CANDLES (the person's case all through a session) moves no clock: the making keeps its stages, the next ask continues
            ok, kept_, t_, t1 = case("the world's answers", "only adding candles", Path(td_) / "runs-add")
            chk("A LAYING THAT ONLY ADDS CANDLES DURING A MAKING LEAVES IT KEPT: the next ask continues from its stage, the whole run's fills",
                ok and kept_ and t_["continued"] == 1 and t_["made"] == 0, (ok, kept_, t_["continued"], t_["made"]))
            # A WRITER KILLED BETWEEN BEGAN AND ENDED: under way while nobody has laid its cube anew - nothing kept; its next laying ends it
            import subprocess
            killed = ("import os, sys\nsys.path.insert(0, %r)\nimport world as W\nfrom pathlib import Path\nW.WORLD = Path(%r)\n"
                      "R = W._Restating(W.WORLD / \"rig.json\")\nR.began()\nos._exit(3)\n") % (str(HERE), str(W.WORLD))
            rc = subprocess.run([sys.executable, "-c", killed], capture_output=True, text=True, timeout=120).returncode
            dead = W.restated()
            owed_seen.clear()
            ok_d, kept_d, _t, _t1 = case("the world's answers", "only adding candles", Path(td_) / "runs-dead")
            owed = owed_seen == [True]
            ok_e, kept_e, _t, _t1 = case("the world's answers", "only adding candles", Path(td_) / "runs-ended")
            chk("A WRITER KILLED BETWEEN BEGAN AND ENDED: the clock says under way (its lock let go with it, its began open) and a making keeps nothing, saying so; the writer's next laying, which only adds, finds it owed and its end ends it - then a making keeps",
                rc == 3 and dead[1] and ok_d and not kept_d and owed and not W.restated()[1] and ok_e and kept_e, (rc, dead, ok_d, kept_d, owed, W.restated(), ok_e, kept_e))
            # A STOPPED WRITER OF A CUBE THE WORLD NO LONGER HOLDS (its json gone: a size no longer kept) holds nothing up
            rc2 = subprocess.run([sys.executable, "-c", killed.replace("rig.json", "gone.json")], capture_output=True, text=True, timeout=120).returncode
            under_gone = W.restated()[1]
            (W.WORLD / "gone.json").write_text("{}")
            under_held = W.restated()[1]
            (W.WORLD / "gone.json").unlink()
            chk("...A STOPPED WRITER OF A CUBE NO JSON NAMES HOLDS NOTHING UP: under way while its json stands, not once it is gone",
                rc2 == 3 and under_held and not under_gone, (rc2, under_held, under_gone))
            # AN ENTRY KEPT UNDER THE OLD NAME IS NEVER READ: kept by earlier code it may hold cells the world no longer holds
            global KEPT_AS
            name_was = KEPT_AS
            KEPT_AS = "an earlier name"
            try:
                case("the world's answers", "before its making", Path(td_) / "runs-name")
            finally:
                KEPT_AS = name_was
            t_ = tally()
            piece(("moved", "the world's answers", "before its making"), lambda: make()[0], Live(Moving("the world's answers"), cal, cut), at_of(0), at_of(240), lambda t__: ("the declared read", int(t__)), root=Path(td_) / "runs-name")
            chk("AN ENTRY KEPT UNDER THE OLD NAME IS NOT READ: kept under another name, the same ask makes the run from its first candle",
                t_["made"] == 1 and t_["continued"] == 0, (t_["made"], t_["continued"]))
            # EACH HALF OF THE RULE BROKEN ONCE: the case goes red
            g_ = globals()
            reds = {}
            clock_was, stood_was = g_["world_clock"], g_["world_stood"]
            g_["world_clock"] = lambda: (10 ** 9, False)               # the first read skipped: what the second reads is never the first
            g_["world_stood"] = lambda c0: not _clock_now()[1]
            try:
                reds["the first read skipped"] = case("the world's answers", "after its stepping", Path(td_) / "runs-b1")[0]
            finally:
                g_["world_clock"], g_["world_stood"] = clock_was, stood_was
            g_["world_stood"] = lambda c0: True                         # the second read skipped
            try:
                reds["the second read skipped"] = case("the world's answers", "after its stepping", Path(td_) / "runs-b2")[0]
            finally:
                g_["world_stood"] = stood_was
            broken["began"] = True                                       # the writer's began removed
            try:
                reds["the writer's began removed"] = case("the world's answers", "after its stepping", Path(td_) / "runs-b3")[0]
            finally:
                broken["began"] = False
            chk("...EACH HALF BROKEN GOES RED: the first read skipped, the second read skipped, the writer's began removed - each keeps the stage made over the old cells",
                not any(reds.values()), reds)
        finally:
            W.held_id, dq._load, W.WORLD = was
            S.Run.go = orig_go
    chk("...the correction moves the run's fills (the rig can see the hole)", whole["old"] != whole["new"] and len(whole["new"]) > 10, (len(whole["old"]), len(whole["new"])))
    return said


def _selftest():
    import contextlib
    import scratch

    @contextlib.contextmanager
    def _tmp_dir():                                             # a rig's folder, removed once the writer has written what was kept into it
        with scratch.block() as d_:
            try:
                yield d_
            finally:
                _WRITER.flush()

    def _disk(*a_, **k_):                                         # a kept file as the rig reads it: what was kept so far written first
        _WRITER.flush()
        return _from_disk(*a_, **k_)
    def _fresh():                                               # a process started fresh: the last one's files written, nothing in memory
        _WRITER.flush()
        _MEM.clear()
        _STAMP.clear()

    import random
    import scratch
    import simulate as S
    import timeline as TL
    import rule_strategy as RS
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    chk("WHO ANSWERED A CANDLE IS WRITTEN BY THE ANSWERER: the recorder's own rigs (answered.py), beneath every key here", answered._selftest())
    _answered_world_selftest(chk)
    _constants_selftest(chk)
    _identity_once_selftest(chk)
    _one_selftest(chk)
    _wants_look_selftest(chk)
    _give_way_selftest(chk)
    _words_rhythm_selftest(chk)
    _step_lock_selftest(chk)
    _rig_door_selftest(chk)
    _rig_line_records_selftest(chk)
    _moved_while_made_selftest(chk)
    _world_sizes_once_selftest(chk)
    # A KEPT STAGE LIVES WHILE THE RUN MADE FROM IT IS KEPT: N entries read by one making, its run held, asked again; the run let go, asked again
    import gc
    held_root = Path(scratch.folder(prefix="orchard-held-"))
    N = 99                                                      # a mix's one ask (more than the count of 48 the memo kept before)
    for i in range(N):
        put(("held", i), {"key": ("held", i), "code": run_code(), "stages": [{"at": i}], "made": 0.0}, held_root)
    _WRITER.flush()                                             # kept by an earlier process: its files written
    gc.collect()
    opened = []
    read_was = fileio.read_bytes
    fileio.read_bytes = lambda p_, *a, **k: (opened.append(str(p_)), read_was(p_, *a, **k))[1]
    try:
        n0 = len(_MEM)
        with holding() as held_by_run:                          # the first ask's making: what it reads, its run holds
            first = [load(("held", i), held_root) for i in range(N)]
        a1 = len(opened)
        del first
        gc.collect()
        again = [load(("held", i), held_root) for i in range(N)]   # the second ask, its run still kept
        a2 = len(opened) - a1
        del again
        held_by_run = None                                      # the run let go (its memo evicted it)
        gc.collect()
        a3_0 = len(opened)
        third = [load(("held", i), held_root) for i in range(N)]
        a3 = len(opened) - a3_0
        del third
        gc.collect()
        left = len(_MEM)
    finally:
        fileio.read_bytes = read_was
        import shutil as _sh_h
        _sh_h.rmtree(held_root, ignore_errors=True)
    chk("A KEPT STAGE LIVES WHILE THE RUN MADE FROM IT IS KEPT: an ask reading %d stages opens each file once across two asks while its run is kept; the run let go, the next ask opens them again, and the memo holds nothing nothing holds" % N,
        n0 == 0 and a1 == N and a2 == 0 and a3 == N and left == 0, (n0, a1, a2, a3, left))
    import candles as C
    # WHAT A KEPT RUN READ (2026-11-04, kept.reads_of): a record states what it is through a moment; what lies after it, or only runs on, moves nothing
    m_ = {"holder": True, "stretches": [["A", 100, 300], ["B", 600, 900]], "split_moments": [[700, 0.5]]}
    rd = lambda upto=550, **k: C._security_read(dict(m_, **k), upto)
    chk("WHO A SECURITY IS THROUGH A MOMENT: a stretch that runs on past the moment, or begins after it, moves nothing",
        rd() == rd(stretches=[["A", 100, 300], ["B", 600, 950]]) and rd() == rd(stretches=[["A", 100, 300]]) and rd() == rd(stretches=[["A", 100, 300], ["C", 560, 950]])
        and C._security_read({"holder": True, "stretches": [["A", 100, 700]], "split_moments": []}, 550) == C._security_read({"holder": True, "stretches": [["A", 100, 800]], "split_moments": []}, 550))
    chk("...a ticker's stretch moved before it (a hole filled, a stretch cut), a split at any moment, or the ticker lost: it reads otherwise",
        rd() != rd(stretches=[["A", 100, 200], ["B", 600, 900]]) and rd() != rd(stretches=[["A", 100, 300], ["X", 400, 500], ["B", 600, 900]])
        and rd() != rd(split_moments=[]) and rd() != rd(split_moments=[[700, 0.5], [900, 0.25]]) and rd() != rd(holder=False))
    _code_selftest(chk)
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
    turn = lambda src_, exec_: {"buy": [{"when": {"src": src_, "what": "upturn"}, "exec": exec_}], "sell": [{"when": {"src": src_, "what": "downturn"}, "exec": exec_}]}   # a rule on a swings indicator's turns
    make = lambda: [S.Run(RS.Rule("T", turn("swingsclwig20:2", "next_open"), DAY), ["T"], cal)]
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
    # A PIECE OF A LARGER RUN (2026-11-04): kept by what it read, whatever else moved
    with _tmp_dir() as td_p:
        root_p, store_p = Path(td_p) / "runs", Path(td_p) / "store"

        class LiveP(TL.Truncated):
            def latest(self):
                return self._cut
        made_p, moved_at, steps_p = [], [None], []

        def read_id_p(t):
            return ("the cells before", int(t), moved_at[0] if moved_at[0] is not None and int(t) > moved_at[0] else None)

        def make_p():
            made_p.append(1)
            return make()[0]
        first_p = XT.stretch(cal, days[0]["date"], None)[0]
        reach_of = lambda i_: XT.stretch(cal, days[i_]["date"], None)[0]
        go_p = lambda i_, re_: piece(("piece", "T"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, root=root_p)
        whole_to = lambda i_: [x for x in key(full) if x[0] < end_of(days[i_]["date"])]
        on = go_p(250, 240)
        made_whole = len(made_p) == 1 and key(on) == whole_to(250)
        ats = [st["for"] for st in load(("piece", "T"), root_p)["stages"]]   # the moments of the one set each stage stands for
        halving = len(ats) >= 6 and all((ats[-1] - ats[i_]) >= 1.9 * (ats[-1] - ats[i_ + 1]) for i_ in range(len(ats) - 2))
        _fresh()
        on2 = go_p(290, 280)
        continued = len(made_p) == 1 and key(on2) == whole_to(290)
        _fresh()
        moved_at[0] = reach_of(279)                                  # a candle just before the newest stage moved: a stage before it stands
        on3 = go_p(291, 281)
        near = len(made_p) == 1 and key(on3) == whole_to(291)
        moved_at[0] = int(first_p) - 1                               # one before every stage: it starts again, the same fills
        _fresh()
        on4 = go_p(292, 282)
        start_over = len(made_p) == 2 and key(on4) == whole_to(292)
        made_p.clear()
        moved_at[0] = None
        before_all = int(first_p) - 20000 * 86400 * 10 ** 9                # every stage moment but the newest few lies before the run's first decision: its later ones are kept all the same
        go_b = lambda: piece(("piece", "born late"), make_p, LiveP(src, cal, end_of(days[250]["date"])), before_all, reach_of(240), read_id_p, root=root_p)
        late = go_b()
        kept_late = load(("piece", "born late"), root_p)["stages"]
        _fresh()
        late2 = go_b()
        chk("A RUN BORN AFTER A STAGE'S MOMENT KEEPS THE STAGES AFTER ITS FIRST DECISION: a moment with no state is passed, it does not stop the rest; asked again it is read, not made",
            len(kept_late) >= 3 and len(made_p) == 1 and key(late2) == key(late), (len(kept_late), made_p))

        class StoppedP(LiveP):                                       # a run with nothing to decide past its candles, under data that reaches further: an instrument whose life ended
            def latest(self):
                return end_of(days[290]["date"])
        made_p.clear()
        go_s = lambda: piece(("piece", "stopped"), make_p, StoppedP(src, cal, end_of(days[250]["date"])), first_p, reach_of(280), read_id_p, root=root_p)
        stopped = go_s()
        last_at = load(("piece", "stopped"), root_p)["stages"][-1]["at"]
        stands_at_decision = last_at == stopped.prev
        moved_at[0] = reach_of(270)                                  # a cell past its last decision moved: nothing it read
        _fresh()
        stopped2 = go_s()
        chk("A STAGE STANDS AT ITS LAST DECISION: what it read ends there, so a cell moved past the run's last decision neither makes it nor writes it again",
            stands_at_decision and len(made_p) == 1 and key(stopped2) == key(stopped) and load(("piece", "stopped"), root_p)["stages"][-1]["at"] == last_at, (stands_at_decision, made_p, XT.wall(last_at), XT.wall(stopped.prev)))
        # MEMORY HOLDS EVERY STAGE OF A PIECE while its run is kept: continuing it and keeping it again read nothing back; its file is written
        # after the reply, whole or not at all
        moved_at[0] = None
        made_p.clear()
        go_h = lambda i_, re_: piece(("piece", "held"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, root=root_p)
        with holding() as run_h:                                      # the run made from it, kept
            go_h(250, 240)
        _WRITER.flush()
        disk_h = lambda: _from_disk(("piece", "held"), root_p)["stages"]
        all_held = [st["at"] for st in load(("piece", "held"), root_p)["stages"]] == [st["at"] for st in disk_h()] and len(disk_h()) >= 6
        _fresh()
        reads, real_from_disk = [], _from_disk

        def counted_from_disk(*a_, **k_):
            reads.append(1)
            return real_from_disk(*a_, **k_)
        globals()["_from_disk"] = counted_from_disk
        try:
            with holding() as run_h2:
                on_h = go_h(290, 280)                                 # a laying: continued from the newest stage, the new ones kept beside the older
                moved_at[0] = reach_of(279)                           # the newest stage no longer holds: a stage before it, from memory
                on_h3 = go_h(291, 281)
                moved_at[0] = None
                on_h4 = go_h(292, 282)
        finally:
            globals()["_from_disk"] = real_from_disk
        once = len(reads) == 1 and key(on_h) == whole_to(290) and key(on_h3) == whole_to(291) and key(on_h4) == whole_to(292) and len(made_p) == 1
        _WRITER.flush()
        before = disk_h()
        _WRITER.hold.clear()                                          # the writer held: the reply must not wait for it
        t0_ = time.perf_counter()
        with holding() as run_h5:
            on_h5 = go_h(293, 283)
        waited = time.perf_counter() - t0_
        no_wait = key(on_h5) == whole_to(293) and _WRITER.pending() >= 1 and [st["at"] for st in disk_h()] == [st["at"] for st in before]
        with _WRITER._cv:                                             # the process stops between the reply and the write: the system lets its locks go
            _WRITER._order.clear()
            _WRITER._want.clear()
            for lks_ in _WRITER._locks.values():
                for lk_ in lks_:
                    lk_.__exit__(None, None, None)
            _WRITER._locks.clear()
        _WRITER.hold.set()
        _MEM.clear()
        stop_before = [st["at"] for st in disk_h()] == [st["at"] for st in before]
        real_replace = fileio.replace

        def torn(*a_, **k_):
            raise OSError("the process stopped inside the write")
        fileio.replace = torn
        try:
            with holding() as run_h6:
                go_h(294, 284)
            _WRITER.flush()
        finally:
            fileio.replace = real_replace
        _MEM.clear()
        stop_inside = [st["at"] for st in disk_h()] == [st["at"] for st in before]
        with holding() as run_h7:
            after_stop = go_h(295, 285)
        del run_h, run_h2, run_h5, run_h6, run_h7
        chk("MEMORY HOLDS EVERY STAGE OF A PIECE, AND ITS FILE IS WRITTEN AFTER THE REPLY: memory holds what the file holds; a process started fresh reads a piece's file once over a laying, a re-step from an older stage and the next ask; a reply never waits on the file (the writer held, the reply in %.2f s, the file as it was); a stop before the write or inside it leaves the earlier file whole, and the next ask is the whole run" % waited,
            all_held and once and no_wait and stop_before and stop_inside and key(after_stop) == whole_to(295), (all_held, len(reads), once, no_wait, stop_before, stop_inside, made_p))
        moved_at[0] = None
        chk("A PIECE OF A LARGER RUN IS KEPT BY WHAT IT READ: made once, fill for fill the whole run; stages at distances that halve toward the laid cells' end; continued from the newest that stands; a cell moved near the end re-steps from the stage before it, no making; one before them all makes it again; every time the same fills",
            made_whole and halving and continued and near and start_over, (made_p, made_whole, halving, continued, near, start_over, len(ats)))
        # A CORRECTION THE STORE LOGS MOVES NO STAGE UNTIL THE WORLD LAYS IT: a stage reads only what the world holds, and the world's
        # digests (read_id) are the one answer to whether it moved - the store's fix log is no second one
        moved_at[0] = None
        still_q = lambda t_: ("the cells before", int(t_), None)     # a name whose cells never move
        go_f = lambda k_, i_, re_, rid_: piece(("piece", k_), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), rid_, root=root_p)

        def stepped(f_):
            t_ = tally()
            out_ = f_()
            return out_, t_["decisions stepped"], t_["made"]
        for k_ in ("fixed", "control", "untouched"):
            go_f(k_, 250, 240, read_id_p if k_ != "untouched" else still_q)
        cs.log_fix(DAY, "T", days[235]["date"], store_p)             # the vendor corrects a session the newest stages read; the world has not laid it yet
        _fresh()
        on_f, n_f, made_f = stepped(lambda: go_f("fixed", 251, 241, read_id_p))
        _on_c, n_c, _m_c = stepped(lambda: go_f("control", 251, 241, read_id_p))
        go_f("untouched", 251, 241, still_q)
        logged_only = made_f == 0 and n_f == n_c and n_f > 0 and key(on_f) == whole_to(251)
        moved_at[0] = reach_of(235)                                  # the laying: the world lays the corrected session, and what every stage after it read moves
        _fresh()
        on_l, n_l, made_l = stepped(lambda: go_f("fixed", 252, 242, read_id_p))
        _on_u, n_u, _m_u = stepped(lambda: go_f("untouched", 252, 242, still_q))
        _on_c2, n_c2, _m_c2 = stepped(lambda: go_f("control", 252, 242, lambda t_: ("the cells before", int(t_), None)))
        moved_at[0] = None
        chk("A CORRECTION THE STORE LOGS MOVES NO STAGE UNTIL THE WORLD LAYS IT: logged and not laid, a piece continues from its newest stage, stepping only what its twin with no fix steps (%d decisions), and its fills are the whole run's over the world's cells; at the laying the piece whose read moved re-steps from the stage before the corrected session (%d decisions), the one whose read did not move only the new candles (%d, as its twin)" % (n_c, n_l, n_u),
            logged_only and made_l == 0 and n_l > n_u and n_u == n_c2 and key(on_l) == whole_to(252), (made_f, n_f, n_c, made_l, n_l, n_u, n_c2))
        # A ROW LAID AGAIN WITH THE SAME CONTENT MOVES NO STAGE: the world's own digests (world.read_ids) of T's candles as a hand matrix
        # lays them - laid again unchanged (as a correction of the whole market lays every row again), a piece steps only the new candles;
        # one close moved, it re-steps from the stage before that candle
        import world as W_
        st_w = np.array([XT.stretch(cal, d_["date"], None)[0] for d_ in days], dtype=np.int64)
        en_w = np.array([end_of(d_["date"]) for d_ in days], dtype=np.int64)

        def laid(moved_k=None):
            cube_ = np.full((1, len(days), len(W_.FIELDS)), np.nan)
            for k_, d_ in enumerate(days):
                for f_ in ("o", "h", "l", "c", "v"):
                    cube_[0, k_, W_.FIELDS.index(f_)] = d_[f_]
            if moved_k is not None:
                cube_[0, moved_k, W_.FIELDS.index("c")] *= 1.01
            return W_.Matrix("rig", 0.0, DAY, ("session",), int(st_w[0]), int(en_w[-1]), ["T"], st_w, en_w, W_.FIELDS, cube_, None, 0,
                             np.ones((1, len(days)), dtype=bool), None, False)
        lay = [laid()]
        rid_w = lambda t_: W_.read_ids(lay[0], int(np.searchsorted(st_w, int(t_), side="left"))).tobytes()
        go_w = lambda k_, i_, re_: piece(("piece", k_), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), rid_w, root=root_p)
        for k_ in ("relaid", "twin"):
            go_w(k_, 250, 240)
        lay[0] = laid()                                              # the same rows laid again: a new laying, the same content
        _fresh()
        _o_r, n_r, made_r = stepped(lambda: go_w("relaid", 251, 241))
        lay[0] = laid()
        _o_t, n_t, _m_t = stepped(lambda: go_w("twin", 251, 241))
        lay[0] = laid(moved_k=235)                                   # one close moved, a session the newest stages read
        _fresh()
        on_m, n_m, made_m = stepped(lambda: go_w("relaid", 252, 242))
        chk("A ROW LAID AGAIN WITH THE SAME CONTENT MOVES NO STAGE: T's candles in a hand matrix, their stages identified by the world's own digests (read_ids) - laid again unchanged, a piece steps only the new candles (%d decisions, as its twin %d); one close moved, it re-steps from the stage before it (%d), its fills the whole run's" % (n_r, n_t, n_m),
            made_r == 0 and n_r == n_t and n_r > 0 and made_m == 0 and n_m > n_r and key(on_m) == whole_to(252), (made_r, n_r, n_t, made_m, n_m))
    # A STAGE IS KEPT BY WHAT IT READ OF SEEN (2026-11-14): a run deciding a minute before each close (inside its candle) kept in pieces, its
    # identity rule_strategy.Reads._seen_read over the tape's records - the cap is exact: a stage only compared a session's seen with moments
    # inside that session and at or before its own moment, so past both every comparison it made has the same answer
    import rule_strategy as RS_s
    seen_cap = {}                                                       # calendar index -> the moment its record is seen to

    class SeenAt(C.Record):                                          # a record: what was read of it is the cover's (Record.reads)
        def __init__(self, r):
            self.r, self.size = r, r.size

        def held(self, k0, k1, takes, want=None, at=None):
            return self.r.held(k0, k1, takes, want, at)

        def holds(self, k0, k1, want=None, at=None):
            return self.r.holds(k0, k1, want, at)

        def read(self, k0, k1, at=None):
            return self.r.read(k0, k1, at)

        def seen(self, k0, k1, held, at=None):
            out = self.r.seen(k0, k1, held, at)
            for k_, at_ in seen_cap.items():
                if k0 <= k_ <= k1:
                    out[k_ - k0] = at_
            return out

        def first(self):
            return self.r.first()

    class SeenTape(TL.TapeSource):
        def records(self, name):
            return [SeenAt(r) for r in TL.TapeSource.records(self, name)]

    class LiveS(TL.Truncated):
        def latest(self):
            return self._cut
    rng_s, FINE_s = random.Random(11), XT.size_named(1, "minute")       # a session's minutes beside its day: a decision a minute before the close reads the candle so far
    days_s, fine_s, px_s, mins_s = [], [], 100.0, {}
    for d_ in cal.dates[k0:k0 + 120]:
        dy_, mm_ = TL.synth_day(cal, d_, px_s, rng_s)
        days_s.append(dy_)
        fine_s += mm_
        mins_s[d_] = mm_
        px_s = dy_["c"]
    short_of = lambda d_: int(mins_s[d_][-30]["t"])                     # seen to the end of one of its own minutes, thirty before its last
    tape_s = SeenTape({"T": [(DAY, days_s), (FINE_s, fine_s)]})
    make_s = lambda: [S.Run(RS.Rule("T", turn("swingswig20:2", "at_close"), DAY), ["T"], cal)]
    made_s = []

    def make_one():
        made_s.append(1)
        return make_s()[0]

    def fresh(upto):
        r_ = make_s()[0]
        r_.go(LiveS(tape_s, cal, end_of(days_s[upto]["date"])))
        return key(r_)
    post_s = XT.day_parts(cal)[3]
    pick = None
    for i_ in range(100, 20, -1):                                       # a session whose decision a minute before its close changes the fills, the latest such
        k_ = cal.index(days_s[i_]["date"])
        whole_k = fresh(110)
        seen_cap[k_] = short_of(days_s[i_]["date"])                    # seen only short of its close
        short_k = fresh(110)
        seen_cap.clear()
        if whole_k != short_k:
            pick = i_
            break
    root_s, store_s = Path(scratch.folder(prefix="orchard-seen-")) / "runs", None
    R_s = RS_s.Reads({"buy": [], "sell": []}, ["T"], DAY)
    read_s = lambda t_, src_: R_s._seen_read("T", int(t_), src_)        # what a stage read of seen, through the source the piece reads
    reach_s = lambda i_: XT.stretch(cal, days_s[i_]["date"], None)[0]
    first_s = XT.stretch(cal, days_s[0]["date"], None)[0]
    src_at = lambda i_: LiveS(tape_s, cal, end_of(days_s[i_]["date"]))
    go_s = lambda i_, re_: (lambda src_: piece(("piece", "seen"), make_one, src_, first_s, reach_s(re_), lambda t_: read_s(t_, src_), root=root_s))(src_at(i_))
    try:
        k_p = cal.index(days_s[pick]["date"])
        seen_cap[k_p] = short_of(days_s[pick]["date"])
        go_s(106, 104)                                                  # made with the session seen short: its decision before the close not made
        newest = _disk(("piece", "seen"), root_s)["stages"][-1]
        seen_cap[k_p] = int(post_s[k_p + 1])                           # the session asked again after its end: seen whole now
        refused = newest["read"] != read_s(newest["at"], src_at(110))
        as_kept = S.Run.loads(newest["run"])                             # the newest stage continued as if nothing moved
        as_kept.go(LiveS(tape_s, cal, end_of(days_s[110]["date"])))
        _fresh()
        after = go_s(110, 106)
        made_after_moved = len(made_s)
        newest2 = _disk(("piece", "seen"), root_s)["stages"][-1]
        k_w = cal.index(days_s[pick + 2]["date"])                       # a session already seen whole, asked again a day later
        seen_cap[k_w] = int(post_s[k_w + 2])
        held_id = newest2["read"] == read_s(newest2["at"], src_at(111))
        _fresh()
        again = go_s(111, 106)
    finally:
        seen_cap.clear()
        import shutil as _sh_s
        _sh_s.rmtree(root_s.parent, ignore_errors=True)
    chk("A STAGE IS KEPT BY WHAT IT READ OF SEEN (the cap exact: a stage only compared a session's seen with moments inside it and at or before its own): a session seen short under a run deciding a minute before each close, "
        "then seen whole - the newest stage refused, the run continued from an older one equal to the fresh make fill for fill, nothing made again; continued from the refused stage it would not be",
        pick is not None and refused and key(after) == fresh(110) and key(as_kept) != fresh(110) and made_after_moved == 1, (pick, refused, made_s, key(as_kept) != fresh(110)))
    chk("...a session already seen whole, asked again a day later: the identity holds, the newest stage continued, nothing made again - the fresh make fill for fill",
        held_id and key(again) == fresh(111) and len(made_s) == 1, (held_id, made_s))
    # through go(): a source with a latest moment is kept and continued; a fix before the kept day starts it again
    with _tmp_dir() as td:
        root, store = Path(td) / "runs", Path(td) / "store"

        class Filed:                                              # a tape's record answering as the store does: from its file, (size, name)
            def __init__(self, r, name):
                self.r, self.name_ = r, name

            def __getattr__(self, a_):
                return getattr(self.r, a_)

            def read(self, k0, k1, at=None):
                out = self.r.read(k0, k1, at)
                if len(out["start"]):
                    answered.store(self.name_, self.r.size, int(out["start"][0]), int(out["end"][-1]), {(self.r.size, self.name_)})
                return out

        class Filing:                                             # the tape, its records answering as the store's
            def __init__(self, s):
                self.s = s

            def __getattr__(self, a_):
                return getattr(self.s, a_)

            def records(self, name):
                return [Filed(r, name) for r in self.s.records(name)]

        class Live(TL.Truncated):                                 # the data as it stood at a cut, saying its cut is its latest moment (a live source's now)
            def latest(self):
                return self._cut
        src_f = Filing(src)
        made = []

        def mk():
            made.append(1)
            return make()
        r1 = go("rig", mk, Live(src_f, cal, end_of(days[250]["date"])), root=root, store=store)[0]
        r2 = go("rig", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("go(): the first ask runs from the first candle and keeps it; the second continues from the kept copy - made once, its fills the whole run's",
            len(made) == 1 and key(r2) == key(full) and key(r1) == [f for f in key(full) if f[0] <= end_of(days[250]["date"])], (len(made),))
        _fresh()
        r3 = go("rig", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("...after a restart (memory cleared) it continues from the disk: still made once", len(made) == 1 and key(r3) == key(full), len(made))
        seq0 = cs.fix_seq(store)
        cs.log_fix(DAY, "T", days[295]["date"], store)
        day_at = XT.stretch(cal, days[295]["date"], None)[0]
        chk("A KEPT ENTRY HOLDS BY THE MOMENT IT STANDS AT: a fix of a session already read at its close does not hold, wherever that moment lies; one kept before the session began holds",
            not holds({"keep_at": end_of(days[295]["date"]), "seq": seq0, "files": {(DAY, "T")}}, cal, store) and holds({"keep_at": day_at, "seq": seq0, "files": {(DAY, "T")}}, cal, store)
            and not holds({"keep_at": end_of(days[295]["date"]) + 2 * 86400 * 10 ** 9, "seq": seq0, "files": {(DAY, "T")}}, cal, store))
        cs.log_fix(DAY, "T", days[296]["date"], store)              # a correction inside the newest days: after the kept moment (BACK days before the last)
        go("rig", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix after the kept day: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "U", days[10]["date"], store)               # a correction of a file it never read
        go("rig", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix of a file it never read: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "T", days[10]["date"], store)               # Polygon corrects an old session it read
        r4 = go("rig", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("a fix of a file it read, before the kept day: it starts again from the first candle", len(made) == 2 and key(r4) == key(full), len(made))
        # A KEPT RUN IS KEYED BY WHAT THE WORLD ANSWERED IT: the world's digest of those cells through the moment it is kept at
        # (world.held_id), never the store's files for them - a correction the store logs moves nothing until the world lays it
        import dataset_query as dq_w
        import world as W_w

        class Worlded:                                            # a tape's record answering as the world does
            def __init__(self, r, name):
                self.r, self.name_ = r, name

            def __getattr__(self, a_):
                return getattr(self.r, a_)

            def read(self, k0, k1, at=None):
                out = self.r.read(k0, k1, at)
                if len(out["start"]):
                    answered.world(self.name_, self.r.size, int(out["end"][-1]))
                return out

        class InWorld(Filing):
            def records(self, name):
                return [Worlded(r, name) for r in self.s.records(name)]
        digest, asked_through = {"T": b"the cells as laid"}, []

        def held_id_w(ds_, n_, z_, through_):
            asked_through.append(int(through_))
            return digest.get(n_)
        was_w = (W_w.held_id, dq_w._load)
        W_w.held_id, dq_w._load = held_id_w, (lambda: {})
        try:
            src_w = InWorld(src)
            made_w = []

            def mk_w():
                made_w.append(1)
                return make()
            go("world", mk_w, Live(src_w, cal, end_of(days[250]["date"])), root=root, store=store)
            go("world", mk_w, Live(src_w, cal, end_of(days[299]["date"])), root=root, store=store)
            kept_at = load("world", root)["keep_at"]
            once = len(made_w) == 1 and asked_through[-1] == kept_at
            cs.log_fix(DAY, "T", days[20]["date"], store)          # the vendor corrects an old session it read; the world has not laid it
            go("world", mk_w, Live(src_w, cal, end_of(days[299]["date"])), root=root, store=store)
            unlaid = len(made_w) == 1
            digest["T"] = b"the cells as laid"                     # laid again, the same content
            go("world", mk_w, Live(src_w, cal, end_of(days[299]["date"])), root=root, store=store)
            same = len(made_w) == 1
            digest["T"] = b"a cell laid with the correction"
            r_w = go("world", mk_w, Live(src_w, cal, end_of(days[299]["date"])), root=root, store=store)[0]
            moved = len(made_w) == 2 and key(r_w) == key(full)
            # A STAGE KEYS EVERY WORLD ANSWER BY THE WORLD'S DIGEST through its moment: a piece the world answered continues from its newest
            # stage while the digests stand, and from the newest stage before a move once the world lays one
            moved_after = [None]
            W_w.held_id = lambda ds_, n_, z_, through_: b"moved" if moved_after[0] is not None and through_ > moved_after[0] else b"as laid"
            first_w, reach_w = XT.stretch(cal, days[0]["date"], None)[0], XT.stretch(cal, days[290]["date"], None)[0]
            made_pw = []

            def make_pw():
                made_pw.append(1)
                return make()[0]

            def piece_w():
                t_ = tally()
                r_ = piece(("piece", "world"), make_pw, Live(src_w, cal, end_of(days[299]["date"])), first_w, reach_w, lambda t_: ("the declared read", int(t_)), root=root, store=store)
                return r_, t_["decisions stepped"]
            p1, n1 = piece_w()
            p2, n2 = piece_w()
            moved_after[0] = XT.stretch(cal, days[200]["date"], None)[0]
            p3, n3 = piece_w()
        finally:
            W_w.held_id, dq_w._load = was_w
        chk("A KEPT RUN IS KEYED BY WHAT THE WORLD ANSWERED IT: continued, its cells' digest read through the moment it is kept at; a correction the store logs for a session it read moves nothing until the world lays it; laid again the same, nothing; laid with the correction, it starts again - fill for fill the whole run",
            once and unlaid and same and moved, (once, unlaid, same, moved, len(made_w)))
        chk("A STAGE KEYS EVERY WORLD ANSWER BY THE WORLD'S DIGEST through its moment: made once; asked again, continued from its newest stage (few decisions); the world's cells moved after a session, continued from a stage before it (more decisions, never the whole) - every time the whole run's fills",
            len(made_pw) == 1 and n2 < n3 < n1 and key(p1) == key(p2) == key(p3) == key(full), (len(made_pw), n1, n2, n3))
        # A KEPT RUN HOLDS WHILE WHAT IT READ IS WHAT THE WORLD HOLDS (2026-11-04): a series states what it is through a moment, the run compares; the store logged nothing here

        class Says:                                               # the record as the world states it now
            def __init__(self, r):
                self.r = r

            def __getattr__(self, name):
                return getattr(self.r, name)

            def reads(self, upto):
                return said["id"]

        class Stated(Live):
            def records(self, name):
                return [Says(r) for r in Live.records(self, name)]
        said = {"id": "the world as it was"}
        made.clear()
        stated = lambda: go("stated", mk, Stated(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        stated()
        made_first = len(made)
        r5 = stated()
        chk("...a series that reads as it did: the kept run continues", made_first == 1 and len(made) == 1 and key(r5) == key(full), len(made))
        chk("...and it knows what it read: the series through its door, at its size", load("stated", root)["read"] == {("T", DAY)} and load("stated", root)["reads"] == {("T", DAY): "the world as it was"}, load("stated", root)["read"])
        was_entry = load("stated", root)
        put("stated", {k_: v_ for k_, v_ in was_entry.items() if k_ not in ("read", "reads")}, root)
        _fresh()
        chk("AN ENTRY THAT DOES NOT SAY WHAT IT READ is no entry: refused at load, so nothing past it can meet one without it", load("stated", root) is None)
        put("stated", was_entry, root)
        said["id"] = "the world moved"
        r6 = stated()
        chk("A SERIES THAT READS OTHERWISE NOW (a set's members, a security's tickers, moved under a kept run, no fix logged): it starts again from the first candle, and is kept by what it read now", len(made) == 2 and key(r6) == key(full) and load("stated", root)["reads"] == {("T", DAY): "the world moved"}, len(made))
        stated()
        chk("...and from there it continues", len(made) == 2, len(made))
        # ONE RUN PER KEY AT A TIME: two asks at once make it once; a cancelled ask stops its own waiting, never the run
        import derivations as D
        made.clear()
        slow = threading.Event()

        def mk_slow():
            made.append(1)
            slow.wait(5)
            return make()
        got, errs, seen, waits = {}, {}, {}, {}

        def ask(name, job):
            D.bind(job)
            D.waits_into(waits.setdefault(name, {}))
            try:
                got[name] = go("flight", mk_slow, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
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
        chk("...A WAIT ON ANOTHER'S MAKING IS NAMED: the second ask says in its line that it waited on a run another ask is making, as long as it waited; the first, which made it, says no such wait",
            waits.get("second", {}).get("a run another ask is making", 0) >= 0.5 and "a run another ask is making" not in waits.get("first", {}), waits)
        chk("...an ask whose job is cancelled while it waits stops waiting (JobCancelled) - the run it waited for is made and kept all the same",
            "cancelled" in errs and "cancelled" not in got and load("flight", root) is not None, (sorted(errs), sorted(got)))
        fa = (seen.get("first") or {}).get("at")
        chk("...the run reports the moment it has decided to on its asking job's progress: the last one it made (epoch ms)",
            "first" in got and fa is not None and fa == got["first"].prev // 1_000_000, (fa, got.get("first") and got["first"].prev))
        # STOPPED BY ITS ASKS (every input cancels the work it made pointless at once): when every ask waiting for a
        # run is cancelled, the run stops at its next decision and is KEPT as it stands; the next ask continues from there
        import simulate as S
        made.clear(); _fresh()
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
                res[name] = go("stop", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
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
        r5 = go("stop", mk, Live(src_f, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("...the next ask continues from where it stood: the whole run's fills, nothing made again", key(r5) == key(full) and len(made) == 1, (len(made),))
    # AT ANY STOP EVERY FILE IS WHOLE, THE EARLIER OR THE LATER: real processes, ended as a server ends (os._exit, the reload's) and as
    # one that returns; a stop inside a write leaves its .tmp - a file no key reaches, never read, so the machine's keeper takes it first when the disk needs room (keeper.py)
    import subprocess as _sp
    child = """
import os, sys, time
sys.path.insert(0, {lib!r})
import fileio
import kept as KP
root, mode, key = {root!r}, {mode!r}, ("stop", "file")
entry = lambda at: {{"key": key, "code": KP.run_code(), "stages": [{{"at": at, "read": "r", "run": b"x" * 2000}}], "made": float(at)}}
KP.put(key, entry(1), root)
KP._WRITER.flush()                                            # the earlier file, written
if mode == "return":                                          # a write in flight as the process returns
    real = fileio.replace
    fileio.replace = lambda *a, **k: (time.sleep(1.0), real(*a, **k))[1]
    KP.put(key, entry(2), root)
    time.sleep(0.3)
    sys.exit(0)
if mode == "exit":                                            # a later entry waiting as the process ends as a server ends
    KP._WRITER.hold.clear()
    KP.put(key, entry(2), root)
    time.sleep(0.2)
    os._exit(3)
if mode == "torn":                                            # stopped inside the write: its .tmp written, never put in place
    fileio.replace = lambda *a, **k: os._exit(3)
    KP.put(key, entry(2), root)
    time.sleep(5)
"""
    ended = {}
    with _tmp_dir() as td_x:
        for mode_ in ("return", "exit", "torn"):
            root_x = str(Path(td_x) / mode_)
            env_x = dict(os.environ, ORCHARD_LOCAL=str(paths.LOCAL), ORCHARD_STATE=str(paths.STATE))   # the rig's own root handed down: a child never falls back to the checkout's .local
            r_ = _sp.run([sys.executable, "-c", child.format(lib=str(HERE), root=root_x, mode=mode_)], env=env_x, capture_output=True, text=True, timeout=120)
            files_ = sorted(q.name.split(".", 2)[-1] if q.name.endswith(".tmp") else q.suffix for q in Path(root_x).iterdir())
            got_ = _from_disk(("stop", "file"), root_x)
            ended[mode_] = (r_.returncode, files_, None if got_ is None else got_["stages"][0]["at"])
    chk("AT ANY STOP EVERY FILE IS WHOLE, THE EARLIER OR THE LATER: a process returning with a write in flight finishes it (the later file, no .tmp); one ended as a server ends with a later entry waiting leaves the earlier file whole (the entry is made again on its next ask); one stopped inside its write leaves the earlier file whole and a .tmp, which nothing in the process removes: the keeper's, a file no key reaches (keeper.py)",
        ended["return"][0] == 0 and ended["return"][2] == 2 and ended["return"][1] == [".pkl"]
        and ended["exit"][0] == 3 and ended["exit"][2] == 1 and ended["exit"][1] == [".pkl"]
        and ended["torn"][0] == 3 and ended["torn"][2] == 1 and any(f_.endswith(".tmp") for f_ in ended["torn"][1]), ended)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
