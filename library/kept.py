"""THE KEPT RUNS (2026-10-11): a strategy's run, started at its series' first candle,
is kept as it stood a few trading days before the data's end and continued from there when it is asked again - the engine never looks
ahead, so the run to a later moment begins with the run to an earlier one, decision for decision (simulate.Run).

Where it is kept: at its last decision before the start of the trading day BACK days before the last one its data reaches - the newest
seven are asked of Polygon again every hour (ingest RECENT), so their candles still change; older ones change only when the store logs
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
import candle_store as cs
import exchange_time as XT

_DAY = XT.size_named(1, "day")   # the calendar's trading day, as a size of the one cut
import fileio
import paths

BACK = 8                                         # trading days before the data's last one a run is kept at (the newest seven are asked again hourly)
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
    inner one read."""

    def __enter__(self):
        self.held = {}
        st = getattr(_HOLDING, "stack", None)
        if st is None:
            st = _HOLDING.stack = []
            _HOLDING.memos = []
        st.append(self.held)
        _HOLDING.memos.append({})
        return self.held

    def __exit__(self, *exc):
        _HOLDING.stack.pop()
        _HOLDING.memos.pop()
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


# ---------------------------------------------------------------- ONE CODE IDENTITY PER DERIVATION (2026-11-04) ------------------------
HERE = Path(__file__).resolve().parent
LIBRARY = {p.stem for p in HERE.glob("*.py")}
NOT_THE_CODE = {"lines", "world", "candles", "candle_store", "candles_archive", "dataset_query", "dataset_meta", "derivations", "kept", "ingest", "identity", "reference", "polygon_fetch", "tables", "paths", "fileio", "env", "memo", "procs"}   # THE DATA'S OWN LAYERS: what they answer is what a derivation read (world.cells_id, the membership), so a change to how they answer moves that, not this
ENGINE = ("simulate", "execution", "matcher", "timeline", "rule_strategy", "candle_strategy", "basket_strategy", "signal_strategy", "netflow_strategy")   # what a kept run's code is followed from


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
        elif type(o).__module__ in LIBRARY:
            roots.append(type(o))
            todo += [(at + "." + k, x) for k, x in vars(o).items()]
    return _hashed(*_walk(roots, True, by_name_too=False), sorted(plain))


def _walk(things, follow, also=(), by_name_too=True):
    """code_id's walk: {function's name: its words}, {class's name: its words}. `by_name_too` False: only what the code refers to directly, never every function sharing an attribute's name."""
    funcs, classes, seen, names, by_name, joined = {}, {}, set(), set(), {}, set()
    todo = []
    not_code = NOT_THE_CODE - set(also)

    def join(mod):
        if mod.__name__ in joined or mod.__name__ in not_code or mod.__name__ not in LIBRARY:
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
                todo += [b for b in o.__bases__ if b.__module__ in LIBRARY and b.__module__ not in not_code]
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
            if k in LIBRARY and k not in not_code:                       # a module this function imports where it runs
                try:
                    join(importlib.import_module(k))
                except Exception:                                        # a module that cannot be loaded here runs nothing here
                    pass
        for k in used:
            g = here.get(k)
            if inspect.ismodule(g):
                join(g)
            elif (inspect.isfunction(g) or inspect.isclass(g)) and g.__module__ in LIBRARY and g.__module__ not in not_code:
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


def _path(key, root=None):
    return _root(root) / (hashlib.sha1(repr((run_code(), key)).encode("utf-8")).hexdigest() + ".pkl")


def _from_disk(key, root=None):
    """The entry kept under `key` as its file holds it, whole, or None (none, another code's, or kept before it said what it read)."""
    try:
        entry = pickle.loads(zlib.decompress(fileio.read_bytes(_path(key, root))))
    except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError, zlib.error):
        return None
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


def put(key, entry, root=None):
    """AN ENTRY KEPT: memory holds it at once, and its file is written after the reply (_WRITER) - an ask never waits on a file."""
    mk = (str(_root(root)), key)
    entry = _hold(mk, _MEM.put(mk, entry))
    _WRITER.put(_path(key, root), entry)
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

    def put(self, path, entry):
        with self._cv:
            if path not in self._want:
                self._order.append(path)
            self._want[path] = entry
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
            try:
                _write(path, entry)
            except OSError as e:
                print("kept: %s not written: %s" % (path.name, e), flush=True)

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
                self._busy = True
            try:
                _write(path, entry)
            except OSError as e:                                # a file not written: the entry is made again when next asked, the earlier file whole
                print("kept: %s not written: %s" % (path.name, e), flush=True)
            finally:
                path = entry = None                             # the writer holds no entry once written: memory keeps it only while a run made from it is kept
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()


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


def reads_of(read, source, upto, cal):
    """WHAT A RUN READ, AS THE WORLD HOLDS IT THROUGH THE MOMENT upto (2026-11-04, the rehearsal of the identity fix: a saved rule over the S&P kept its trades on the old set, its own column beside them on
    the new): {(name, size): the ids of the records its candles of that size are built from}, derived on each ask and never stamped. `read`: the series it read through the door (simulate.Run.reading). A
    fact it read moved before upto, the ids differ and the run starts again; moved after, it reads the new fact from there as any run does."""
    import candles as C
    import timeline as TL
    lines = TL.WithLines(source)                                          # as its door read them: a universe's line is the world's
    of = lambda r: of(r.r) if isinstance(r, TL._Cut) else r             # a source's cut of a record reads as the record: what it holds through upto is the same
    return {(n, z): sorted({str(of(r).reads(upto)) for r in lines.records(n) if C.serves(r, z, cal)}) for n, z in read}


def _facts_mark():
    """The world's facts as they stand, as a mark: a run that saw them move is not kept (what it read and what reads_of would say are two worlds)."""
    try:
        return os.stat(paths.WORLD / "facts.json").st_mtime_ns
    except OSError:
        return None


def keep_moment(cal, latest):
    """The moment a run is kept at, for data reaching `latest`: the start of the trading day BACK days before the last one it reaches."""
    start = XT.parts_at(cal, XT.latest_traded(cal, latest) - 1)[0]       # the trading day the data reaches begins
    return XT.back(cal, start, BACK, _DAY)


def stage_moments(first, reach):
    """WHERE A PIECE IS KEPT, BETWEEN ITS FIRST CANDLE AND THE LAID CELLS' END: the end, and back from it at distances that halve toward it - so a cell moved near the end, which the newest candles do, re-steps a few candles, one long ago a share of the history, and no count of days stands anywhere. (Two moments in a nanosecond of each other are one.)"""
    first, reach = int(first), int(reach)
    out, gap = {reach}, reach - first
    while gap > 1:
        gap //= 2
        out.add(reach - gap)
    return sorted(out)


def thinned(stages):
    """The stages kept as a piece moves on: the newest, and going back only a stage at least twice as far from the newest as the one kept after it - the same halving, whatever the moves."""
    if not stages:
        return []
    newest = stages[-1]["at"]
    out, age = [stages[-1]], 0
    for st in reversed(stages[:-1]):
        a = newest - st["at"]
        if a >= 2 * age:
            out.append(st)
            age = a
    return out[::-1]


def tally():
    """THE PIECES A MAKING CONTINUED AND MADE ANEW, THE DECISIONS THEY STEPPED, THE MOST KEPT FILES WAITING FOR THE WRITER, AND THE SERIES
    IT READ BUILT OR BUILT ITSELF, on this thread: {continued, made, decisions stepped, files waiting at most, series read, series built},
    counted from zero at this call - what a making says of itself in the log (strategy._make_run; the series: timeline._Series)."""
    t = {"continued": 0, "made": 0, "decisions stepped": 0, "files waiting at most": 0, "series read": 0, "series built": 0}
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
    """A READ NO IDENTITY COVERS: the run read candles the stage's key would not see move - never kept silently."""


def piece(key, make, source, first, reach, read_id, covers, end=None, root=None, store=None):
    """A PIECE OF A LARGER RUN (2026-11-04, A RUN IS MADE IN PIECES): the run make() builds, carried as far as `source`'s data reaches (to `end`), from the newest stage kept whose cells stand: each stage holds the run at a moment and
    what it read before that moment (read_id(t): the world's digests of it - a stage is kept only through the laid cells' end, `reach`, so nothing it read lies past what they cover, and they are the one answer to whether
    it moved; a correction the store logs moves a stage when the world lays it, never before). A moved cell leaves the stages before it standing, and it re-steps from the nearest; the tail past `reach` is stepped each time,
    never kept. A STAGE IS KEYED BY EVERY READ ITS RUN MADE, as the answerers wrote them (answered.py): the world's answers by the world's digest of those cells through the stage's moment (world.held_id - an
    execution's walk reads the world's cells at sizes read_id does not digest), a line's by the identity covers(name, size) says holds it, and the store's answers - candles the world does not hold, an execution's finest walk among them - key the stage by the store's own clock for exactly their files (`files`, `seq`:
    candle_store.fixes_touching). A read covered by neither refuses the keep (Unkept), and so does a derivation read by its own key (a kept run: answered.kept), which no stage's identity holds. -> the run."""
    import derivations as D
    import simulate as S
    seq = cs.fix_seq(store)                                    # the store's clock before anything is read: a fix logged while the run reads is after it
    entry = load(key, root)
    latest = source.latest()
    held = []
    run = None
    stages = (entry or {}).get("stages") or []
    for i in range(len(stages) - 1, -1, -1):
        st = stages[i]
        if st["at"] <= latest and st["read"] == read_id(st["at"]) and _world_ids(st["world"], st["at"]) == st["world"] and not _rewritten_before(st["files"], st["seq"], st["at"], store):
            run, held = S.Run.loads(st["run"]), stages[:i + 1]
            break
    if run is None:
        MADE[0] += 1
        run = make()
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        t_["continued" if held else "made"] += 1
    want = [t for t in stage_moments(first, min(int(reach), latest)) if not held or t > held[-1]["at"]]
    tick = lambda k, n, T: D.check()
    before = run.decisions
    with answered.recording() as rec:
        got = run.go(source, end, progress=tick, stages=want)
    if t_ is not None:
        t_["decisions stepped"] += run.decisions - before
    if run.halted is None:
        world_, store_, line_, kept_ = rec.snapshot()
        inherited = set(held[-1]["files"]) if held else set()
        asked_w = set(world_) | (set(held[-1]["world"]) if held else set())
        fresh = []
        for m_, b_ in got:
            if held and m_ <= held[-1]["at"]:
                continue
            bare = sorted([("line", n_, str(z_)) for (n_, z_), (t0_, _t1) in line_.items() if t0_ < m_ and not covers(n_, z_)]
                          + [("kept", str(k_)[:80], "") for k_ in kept_])   # a derivation read by its own key: no stage's identity holds that key
            if bare:
                raise Unkept("%s read what no identity of its stage covers: %s" % (key, bare[:6]))
            files = inherited | {f for (_n, _z), (t0_, _t1, fs) in store_.items() if t0_ < m_ for f in fs}
            fresh.append({"at": int(m_), "run": b_, "read": read_id(m_), "world": _world_ids(asked_w, m_), "files": frozenset(files), "seq": seq})
        if fresh:
            put(key, {"key": key, "code": run_code(), "stages": thinned(held + fresh), "made": time.time()}, root)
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
        if waiting and all(D.is_cancelled(j) for j in waiting):
            raise D.JobCancelled(job, D._CANCELLED.get(job))
        D.note(job, k, n, T)
    seq = cs.fix_seq(store)                                    # noted before anything is read: a fix logged while it runs is after it
    mark = _facts_mark()
    at = keep_moment(cal, latest)
    entry = load(key, root)
    runs = None
    if entry is not None and entry["keep_at"] <= latest and answers_hold(entry, cal, store) and reads_of(entry["read"], source, entry["keep_at"], cal) == entry["reads"]:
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
        return {"key": key, "code": run_code(), "seq": seq, "keep_at": stood_at, "files": files, "world": world_ids, "read": read, "reads": reads_of(read, source, stood_at, cal), "runs": runs_, "made": time.time()}
    with answered.recording() as rec:
        try:
            kept = [r.go(source, end, keep_at=at, progress=told) for r in runs]
        except D.JobCancelled:
            stood = [r.dumps() for r in runs if r.prev is not None and r.halted is None]   # STOPPED BY ITS ASKS: kept as it stands at its last decision, so the same ask later continues from there
            if stood and len(stood) == len(runs) and _facts_mark() == mark:
                put(key, kept_as(max(r.prev for r in runs) - 1, stood), root)   # a nanosecond before the last decision's moment: inside its trading day (a decision at a candle's end sits on the day's boundary - the gate found a Saturday 00:00 in no day)
            raise
    if kept and all(k is not None for k in kept) and all(r.halted is None for r in runs) and _facts_mark() == mark:
        put(key, kept_as(at, kept), root)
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
    return path.with_name(path.name + ".making")         # held by the one process making the key, which says its progress in it (FileLock.say)


def _want_path(path, pid):
    return path.with_name(path.name + ".want.%d" % pid)   # held by each process while it has asks waiting on the key


_ONES = {}                                          # key -> its making in this process (_Making)
_ONES_LOCK = threading.Lock()
_IN = threading.local()                             # the making this thread works for: a build read inside it is wanted while it is


class _Making:
    """ONE MAKING OF A KEY IN THIS PROCESS: its askers, how far it is, its value or its error; on its own thread, so an asker's cancel ends
    that asker's wait at once and the making goes on while anyone wants it. On the machine, one process makes the key (the lock beside its
    kept file); this process's making waits there, saying the maker's progress, and reads the kept file when the lock is let go."""

    def __init__(self, k, path, said):
        self.k, self.path, self.said = k, path, said
        self.askers = []                            # guarded by _ONES_LOCK
        self.done = threading.Event()
        self.value = self.error = None
        self.prog = None                            # (done, total): this making's, or the maker's on the machine while this one waits
        self.over = False
        self._wrote = None
        self._lock = None                           # the key's lock on the machine while this process makes it

    def wanted_here(self):
        with _ONES_LOCK:
            a = list(self.askers)
        return any(x.live() for x in a)

    def wanted(self):
        """Does anyone want it: an asker here, or a process holding its want for the key."""
        return self.wanted_here() or self._wanted_elsewhere()

    def _wanted_elsewhere(self):
        if self.path is None:
            return False
        mine = _want_path(self.path, os.getpid())
        return any(p != mine and fileio.held(p) for p in self.path.parent.glob(self.path.name + ".want.*"))

    def step(self, done, total):
        """THE MAKING'S CHECKPOINT: how far it is (said to every asker, here and in other processes), and its stop when nobody wants it."""
        self.prog = (int(done), int(total))
        if self._lock is not None and self.prog != self._wrote:
            self._lock.say(json.dumps({"done": self.prog[0], "total": self.prog[1]}))
            self._wrote = self.prog
        if not self.wanted():
            raise Unwanted(self.k)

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
        try:
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                stack.enter_context(fileio.FileLock(_want_path(self.path, os.getpid()), wait=None))
                lk = stack.enter_context(fileio.FileLock(_lock_path(self.path), wait=None, check=self._waiting))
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
                stack.close()                       # the lock's words cleared with it
                if self.path is not None:
                    fileio.remove(_want_path(self.path, os.getpid()))   # this process wants it no more: its want goes with it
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
        m.askers.append(asker)
    if start:
        threading.Thread(target=m.run, args=(held, make, answered.on()), name="making " + said, daemon=True).start()
    return m


def _leave(m, asker):
    with _ONES_LOCK:
        m.askers = [a for a in m.askers if a is not asker]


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
                    if me.job and m.prog is not None:
                        D.note(me.job, m.prog[0], m.prog[1])
        finally:
            _leave(m, me)
        if isinstance(m.error, Unwanted):
            if not me.live():
                me.stop()
            continue                                # stopped for want of askers as this one came: made again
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
    import tempfile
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
    with tempfile.TemporaryDirectory() as td:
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
        LIBRARY.add("cid_built")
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
(here / ("pid." + name)).write_text(str(os.getpid()))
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
    import tempfile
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
        w_ = Path(d) / ("table.bin.want." + pid_of(d, name))
        until(w_.exists, name + " waiting (its want file)")

    def send(d, what):
        (Path(d) / what).write_text("1")

    def out_of(p):
        o, e = p.communicate(timeout=120)
        got = [ln_ for ln_ in o.splitlines() if ln_.startswith("OUT ")]
        return _json.loads(got[-1][4:]) if got else {"error": (e or o)[-600:]}

    def log_of(d):
        return [ln_.split() for ln_ in (Path(d) / "log.txt").read_text().splitlines()] if (Path(d) / "log.txt").exists() else []
    with tempfile.TemporaryDirectory() as d:
        stop_reading, read_seen = threading.Event(), []

        def reader():                                              # A READER THAT HOLDS ON: the lock's file open from the first look to after the maker's end, its words and every want read all along
            lk_, fh_ = Path(d) / "table.bin.making", None
            while not stop_reading.is_set():
                if fh_ is None and lk_.exists():
                    fh_ = open(lk_, "rb")
                read_seen.append(fileio.said(lk_))
                for w_ in Path(d).glob("table.bin.want.*"):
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
            left == ["table.bin", "table.bin.making"] and words_left is None and not fileio.held(Path(d) / "table.bin.making") and any(w_ for w_ in read_seen),
            (left, words_left, sum(1 for w_ in read_seen if w_)))
    with tempfile.TemporaryDirectory() as d:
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
    with tempfile.TemporaryDirectory() as d:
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
    with tempfile.TemporaryDirectory() as d:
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
                piece(("answered piece", n), lambda n_=n: make_of(n_)()[0], src(), first, reach, lambda t__: "the declared read", lambda n__, z__: True, root=R.td / "runs")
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


def _selftest():
    TAPE_COVERS = lambda n_, z_: True                              # a rig's tape stands in for the world: every line it reads is the piece's own
    import contextlib
    import tempfile as _tf_k

    @contextlib.contextmanager
    def _tmp_dir():                                             # a rig's folder, removed once the writer has written what was kept into it
        with _tf_k.TemporaryDirectory() as d_:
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

    import random
    import tempfile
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
    # A KEPT STAGE LIVES WHILE THE RUN MADE FROM IT IS KEPT: N entries read by one making, its run held, asked again; the run let go, asked again
    import gc
    held_root = Path(tempfile.mkdtemp(prefix="orchard-held-"))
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
    st_, en_ = [1, 2, 3], [10, 20, 30]
    lr = lambda c, upto=20: C._line_read(st_, en_, [c], upto)
    chk("WHAT A LINE HOLDS THROUGH A MOMENT: a candle after it moves nothing; one by it, or a candle's moment, does; an empty stays an empty",
        lr([1.0, 2.0, 3.0]) == lr([1.0, 2.0, 9.0]) and lr([1.0, 2.0, 3.0]) != lr([1.0, 2.5, 3.0]) and lr([1.0, float("nan"), 3.0]) == lr([1.0, float("nan"), 4.0])
        and lr([1.0, 2.0, 3.0]) != C._line_read([1, 5, 3], en_, [[1.0, 2.0, 3.0]], 20))
    cal_ = XT.Calendar.xnys()
    vals_ = {"c": [1.0, 2.0, 3.0]}
    made_ = lambda t0, t1: {"start": np.array(st_), "end": np.array(en_), "c": np.array(vals_["c"])}
    line_ = C.LineRecord("1D", made_, cal_, 1)
    was_ = line_.reads(20)
    vals_["c"] = [1.0, 2.0, 7.0]
    same_ = line_.reads(20) == was_
    vals_["c"] = [1.5, 2.0, 7.0]
    chk("...a line's record reads its own columns; a maker that says what it read is asked instead; a line with no first candle holds nothing",
        same_ and line_.reads(20) != was_ and C.LineRecord("1D", made_, cal_, 1, reads=lambda upto: "said %d" % upto).reads(20) == "said 20" and C.LineRecord("1D", made_, cal_, None).reads(20) == "")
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
        go_p = lambda i_, re_: piece(("piece", "T"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, TAPE_COVERS, root=root_p)
        whole_to = lambda i_: [x for x in key(full) if x[0] < end_of(days[i_]["date"])]
        on = go_p(250, 240)
        made_whole = len(made_p) == 1 and key(on) == whole_to(250)
        ats = [st["at"] for st in load(("piece", "T"), root_p)["stages"]]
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
        go_b = lambda: piece(("piece", "born late"), make_p, LiveP(src, cal, end_of(days[250]["date"])), before_all, reach_of(240), read_id_p, TAPE_COVERS, root=root_p)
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
        go_s = lambda: piece(("piece", "stopped"), make_p, StoppedP(src, cal, end_of(days[250]["date"])), first_p, reach_of(280), read_id_p, TAPE_COVERS, root=root_p)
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
        go_h = lambda i_, re_: piece(("piece", "held"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, TAPE_COVERS, root=root_p)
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
        with _WRITER._cv:                                             # the process stops between the reply and the write
            _WRITER._order.clear()
            _WRITER._want.clear()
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
        go_f = lambda k_, i_, re_, rid_: piece(("piece", k_), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), rid_, TAPE_COVERS, root=root_p)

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
        go_w = lambda k_, i_, re_: piece(("piece", k_), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), rid_w, TAPE_COVERS, root=root_p)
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

    class SeenAt:
        def __init__(self, r):
            self.r, self.size = r, r.size

        def held(self, k0, k1, want=None, at=None):
            return self.r.held(k0, k1, want, at)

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
    root_s, store_s = Path(tempfile.mkdtemp(prefix="orchard-seen-")) / "runs", None
    R_s = RS_s.Reads({"buy": [], "sell": []}, ["T"], DAY)
    read_s = lambda t_, src_: R_s._seen_read("T", int(t_), src_)        # what a stage read of seen, through the source the piece reads
    reach_s = lambda i_: XT.stretch(cal, days_s[i_]["date"], None)[0]
    first_s = XT.stretch(cal, days_s[0]["date"], None)[0]
    src_at = lambda i_: LiveS(tape_s, cal, end_of(days_s[i_]["date"]))
    go_s = lambda i_, re_: (lambda src_: piece(("piece", "seen"), make_one, src_, first_s, reach_s(re_), lambda t_: read_s(t_, src_), TAPE_COVERS, root=root_s))(src_at(i_))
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
                r_ = piece(("piece", "world"), make_pw, Live(src_w, cal, end_of(days[299]["date"])), first_w, reach_w, lambda t_: ("the declared read", int(t_)), TAPE_COVERS, root=root, store=store)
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
        chk("...and it knows what it read: the series through its door, at its size", load("stated", root)["read"] == {("T", DAY)} and load("stated", root)["reads"] == {("T", DAY): ["the world as it was"]}, load("stated", root)["read"])
        was_entry = load("stated", root)
        put("stated", {k_: v_ for k_, v_ in was_entry.items() if k_ not in ("read", "reads")}, root)
        _fresh()
        chk("AN ENTRY THAT DOES NOT SAY WHAT IT READ is no entry: refused at load, so nothing past it can meet one without it", load("stated", root) is None)
        put("stated", was_entry, root)
        said["id"] = "the world moved"
        r6 = stated()
        chk("A SERIES THAT READS OTHERWISE NOW (a set's members, a security's tickers, moved under a kept run, no fix logged): it starts again from the first candle, and is kept by what it read now", len(made) == 2 and key(r6) == key(full) and load("stated", root)["reads"] == {("T", DAY): ["the world moved"]}, len(made))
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
