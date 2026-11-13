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

Run: python kept.py (rigs)."""
import dis
import hashlib
import importlib
import importlib.util
import inspect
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
_DISK_BYTES = 4 * 1024 ** 3                       # what the kept runs may take on disk: beyond it the least recently written go (a run of years at 15 minutes is ~9 MB)
_LOCK = threading.Lock()
_SWEPT = {}                                      # folder -> when it was last swept
_SWEEP_EVERY = 60.0
_FLIGHT = {}                                     # (folder, key) -> {"done": an Event, "at": the moment the run has decided to} - a run being made
_TALLY = threading.local()                       # this thread's count of the pieces it continued from their kept stages and made anew (tally)
MADE = [0]                                       # how many runs this process has had to make from their first candle: what a reply says, so a landing's proof can tell a run read from a run made


# ---------------------------------------------------------------- ONE CODE IDENTITY PER DERIVATION (2026-11-04) ------------------------
HERE = Path(__file__).resolve().parent
LIBRARY = {p.stem for p in HERE.glob("*.py")}
NOT_THE_CODE = {"lines", "world", "candles", "candle_store", "candles_archive", "dataset_query", "dataset_meta", "derivations", "kept", "ingest", "identity", "reference", "polygon_fetch", "tables", "paths", "fileio", "env", "memo", "procs"}   # THE DATA'S OWN LAYERS: what they answer is what a derivation read (world.cells_id, the membership), so a change to how they answer moves that, not this
ENGINE = ("simulate", "execution", "matcher", "timeline", "rule_strategy", "swing_strategy", "candle_strategy", "basket_strategy", "signal_strategy", "netflow_strategy")   # what a kept run's code is followed from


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
    what they answer is what the derivation read, and is keyed by that. `also`: data layers that ARE the code of this derivation (a membership is made by the world's and the dataset's own functions)."""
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


_RUN_CODE = {}


def run_code():
    """A kept run's code identity: the engine and every strategy, through the functions they can reach. What a piece of a run carries beside the cells it read (world.cells_id) and the membership."""
    if "code" not in _RUN_CODE:
        _RUN_CODE["code"] = code_id(*[importlib.import_module(m) for m in ENGINE], follow=True)
    return _RUN_CODE["code"]


def _root(root=None):
    return Path(root) if root is not None else paths.KEPT / "runs"   # the instance's kept runs (paths.KEPT, 2026-10-31)


def _path(key, root=None):
    return _root(root) / (hashlib.sha1(repr((run_code(), key)).encode("utf-8")).hexdigest() + ".pkl")


def _head(entry):
    """WHAT MEMORY HOLDS OF AN ENTRY: a piece's newest stage alone - its run at the laid cells' end, what the next continuation reads
    (piece); its older stages, read only when that one no longer holds or a laying keeps new ones, stay on disk (an entry carries up to
    nine, the newest an eighth of it). Any other entry (one snapshot) whole."""
    if "stages" not in entry:
        return Kept(entry)
    return Kept(dict(entry, stages=entry["stages"][-1:], head=True))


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
    """The entry kept under `key`: as memory holds it (_head: a piece's newest stage, marked head) while a run made from it is kept
    (holding), else from its file, whole - memory then holding its head."""
    mk = (str(_root(root)), key)                               # the folder it is kept in: a rig's data never answers for the real data
    hit = _MEM.get(mk)
    if hit is not None:
        return _hold(mk, hit)
    entry = _from_disk(key, root)
    if entry is not None:
        _hold(mk, _MEM.put(mk, _head(entry)))
    return entry


def put(key, entry, root=None):
    mk = (str(_root(root)), key)
    _hold(mk, _MEM.put(mk, _head(entry)))
    d = _root(root)
    d.mkdir(parents=True, exist_ok=True)
    p = _path(key, root)
    tmp = p.with_name(p.name + ".%d.%d.tmp" % (os.getpid(), threading.get_ident()))
    tmp.write_bytes(zlib.compress(pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL), 1))   # a piece's stages repeat its fills: 4 to 1, 3 ms
    fileio.replace(tmp, p)
    sweep(d, ".pkl")


def sweep(d, ending):
    """A KEPT FOLDER'S BUDGET: past it the least recently written of its files go."""
    if time.time() - _SWEPT.get(str(d), 0.0) < _SWEEP_EVERY:     # a run of pieces puts hundreds: the folder is read once a minute, never at each
        return
    _SWEPT[str(d)] = time.time()
    files = []
    with os.scandir(d) as it:                                  # the folder read once, each entry's stat once (a glob with two stats a file walked thousands of entries at every put)
        for e in it:
            if e.name.endswith(ending):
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
    """Does a kept entry still hold: no fix logged since it was made touched a file it read, at a session begun before the moment it stands at."""
    for f in cs.fixes_since(entry["seq"], store):
        if (f["size"], f["scope"]) in entry["files"] and XT.stretch(cal, f["first"], None)[0] < entry["keep_at"]:
            return False
    return True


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
    """THE PIECES A MAKING CONTINUED AND MADE ANEW, AND THE SERIES IT READ BUILT OR BUILT ITSELF, on this thread: {continued, made, series
    read, series built}, counted from zero at this call - what a making says of itself in the log (strategy._make_run; the series:
    timeline._Series)."""
    t = {"continued": 0, "made": 0, "series read": 0, "series built": 0}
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


def piece(key, make, source, first, reach, read_id, end=None, root=None, store=None):
    """A PIECE OF A LARGER RUN (2026-11-04, A RUN IS MADE IN PIECES): the run make() builds, carried as far as `source`'s data reaches (to `end`), from the newest stage kept whose cells stand: each stage holds the run at a moment, what
    it read before that moment (read_id(t)) and the files it read (the store's fix log, for what no digest covers). A moved cell leaves the stages before it standing, and it re-steps from the nearest; the tail past the laid cells' end (`reach`) is stepped each time, never kept. -> the run."""
    import derivations as D
    import simulate as S
    cal = XT.Calendar.xnys()
    seq = cs.fix_seq(store)
    entry = load(key, root)
    latest = source.latest()
    held = []
    run = None
    for whole in ((entry,) if not (entry or {}).get("head") else (entry, None)):
        if whole is None:                                      # the newest stage memory holds no longer holds: the older ones, on disk
            entry = _from_disk(key, root)
        stages = (entry or {}).get("stages") or []
        for i in range(len(stages) - 1, -1, -1):
            st = stages[i]
            if st["at"] <= latest and st["read"] == read_id(st["at"]) and holds({"keep_at": st["at"], "seq": st["seq"], "files": st["files"]}, cal, store):
                run, held = S.Run.loads(st["run"]), stages[:i + 1]
                break
        if run is not None:
            break
    if run is None:
        MADE[0] += 1
        run = make()
    t_ = getattr(_TALLY, "t", None)
    if t_ is not None:
        t_["continued" if held else "made"] += 1
    want = [t for t in stage_moments(first, min(int(reach), latest)) if not held or t > held[-1]["at"]]
    tick = lambda k, n, T: D.check()
    got = run.go(source, end, progress=tick, stages=want)
    if run.halted is None:
        files = set(source.files())
        fresh = [{"at": int(m_), "run": b_, "read": read_id(m_), "seq": seq, "files": files} for m_, b_ in got if not held or m_ > held[-1]["at"]]
        if fresh:
            if entry.get("head") if entry else False:          # continued from the newest stage memory held: kept again among the older ones on disk
                below = (_from_disk(key, root) or {}).get("stages") or []
                held = [st for st in below if st["at"] < held[-1]["at"]] + held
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
            D.waited("a run another ask is making", time.perf_counter() - t_wait)   # A WAIT ON ANOTHER'S MAKING IS NAMED: in the ask's line, never its unexplained rest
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
    if entry is not None and entry["keep_at"] <= latest and holds(entry, cal, store) and reads_of(entry["read"], source, entry["keep_at"], cal) == entry["reads"]:
        import simulate as S
        runs = [S.Run.loads(b) for b in entry["runs"]]
    read_before = set(entry["read"]) if runs is not None else set()
    if runs is None:
        MADE[0] += 1
        runs = make()

    def reading():
        """THE SERIES THE RUNS READ THROUGH THEIR DOORS, {(name, size)}, the kept run's own before them among them: what it is kept by, beside the code (reads_of). Read off the doors, so nothing in the engine's code moves for it."""
        return read_before | {(n_, z_) for d_ in doors for n_, z_, _s in d_._series}
    try:
        kept = [r.go(source, end, keep_at=at, progress=told) for r in runs]
    except D.JobCancelled:
        stood = [r.dumps() for r in runs if r.prev is not None and r.halted is None]   # STOPPED BY ITS ASKS: kept as it stands at its last decision, so the same ask later continues from there
        if stood and len(stood) == len(runs) and _facts_mark() == mark:
            read, stood_at = reading(), max(r.prev for r in runs) - 1
            put(key, {"key": key, "code": run_code(), "seq": seq, "keep_at": stood_at, "files": set(source.files()), "read": read, "reads": reads_of(read, source, stood_at, cal), "runs": stood, "made": time.time()}, root)   # a nanosecond before the last decision's moment: inside its trading day (a decision at a candle's end sits on the day's boundary - the gate found a Saturday 00:00 in no day)
        raise
    if kept and all(k is not None for k in kept) and all(r.halted is None for r in runs) and _facts_mark() == mark:
        files = set(source.files()) | (set(entry["files"]) if entry is not None and runs is not None else set())
        read = reading()
        put(key, {"key": key, "code": run_code(), "seq": seq, "keep_at": at, "files": files, "read": read, "reads": reads_of(read, source, at, cal), "runs": kept, "made": time.time()}, root)
    return runs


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
        chk("...THE CODE HASHED IS THE CODE LOADED: a pull landing under a running process moves nothing it keys by", code_id(m1.maker, follow=True) == id1)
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

    # A KEPT STAGE LIVES WHILE THE RUN MADE FROM IT IS KEPT: N entries read by one making, its run held, asked again; the run let go, asked again
    import gc
    held_root = Path(tempfile.mkdtemp(prefix="orchard-held-"))
    N = 99                                                      # a mix's one ask (more than the count of 48 the memo kept before)
    for i in range(N):
        put(("held", i), {"key": ("held", i), "code": run_code(), "stages": [{"at": i}], "made": 0.0}, held_root)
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
    line_ = C.LineRecord("1D", made_, cal_, 1, lambda: set())
    was_ = line_.reads(20)
    vals_["c"] = [1.0, 2.0, 7.0]
    same_ = line_.reads(20) == was_
    vals_["c"] = [1.5, 2.0, 7.0]
    chk("...a line's record reads its own columns; a maker that says what it read is asked instead; a line with no first candle holds nothing",
        same_ and line_.reads(20) != was_ and C.LineRecord("1D", made_, cal_, 1, lambda: set(), reads=lambda upto: "said %d" % upto).reads(20) == "said 20" and C.LineRecord("1D", made_, cal_, None, lambda: set()).reads(20) == "")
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
    # A PIECE OF A LARGER RUN (2026-11-04): kept by what it read, whatever else moved
    with tempfile.TemporaryDirectory() as td_p:
        root_p, store_p = Path(td_p) / "runs", Path(td_p) / "store"

        class LiveP(TL.Truncated):
            def latest(self):
                return self._cut

            def files(self):
                return set()
        made_p, moved_at, steps_p = [], [None], []

        def read_id_p(t):
            return ("the cells before", int(t), moved_at[0] if moved_at[0] is not None and int(t) > moved_at[0] else None)

        def make_p():
            made_p.append(1)
            return make()[0]
        first_p = XT.stretch(cal, days[0]["date"], None)[0]
        reach_of = lambda i_: XT.stretch(cal, days[i_]["date"], None)[0]
        go_p = lambda i_, re_: piece(("piece", "T"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, root=root_p, store=store_p)
        whole_to = lambda i_: [x for x in key(full) if x[0] < end_of(days[i_]["date"])]
        on = go_p(250, 240)
        made_whole = len(made_p) == 1 and key(on) == whole_to(250)
        ats = [st["at"] for st in load(("piece", "T"), root_p)["stages"]]
        halving = len(ats) >= 6 and all((ats[-1] - ats[i_]) >= 1.9 * (ats[-1] - ats[i_ + 1]) for i_ in range(len(ats) - 2))
        _MEM.clear()
        on2 = go_p(290, 280)
        continued = len(made_p) == 1 and key(on2) == whole_to(290)
        _MEM.clear()
        moved_at[0] = reach_of(279)                                  # a candle just before the newest stage moved: a stage before it stands
        on3 = go_p(291, 281)
        near = len(made_p) == 1 and key(on3) == whole_to(291)
        moved_at[0] = int(first_p) - 1                               # one before every stage: it starts again, the same fills
        _MEM.clear()
        on4 = go_p(292, 282)
        start_over = len(made_p) == 2 and key(on4) == whole_to(292)
        made_p.clear()
        moved_at[0] = None
        before_all = int(first_p) - 20000 * 86400 * 10 ** 9                # every stage moment but the newest few lies before the run's first decision: its later ones are kept all the same
        go_b = lambda: piece(("piece", "born late"), make_p, LiveP(src, cal, end_of(days[250]["date"])), before_all, reach_of(240), read_id_p, root=root_p, store=store_p)
        late = go_b()
        kept_late = load(("piece", "born late"), root_p)["stages"]
        _MEM.clear()
        late2 = go_b()
        chk("A RUN BORN AFTER A STAGE'S MOMENT KEEPS THE STAGES AFTER ITS FIRST DECISION: a moment with no state is passed, it does not stop the rest; asked again it is read, not made",
            len(kept_late) >= 3 and len(made_p) == 1 and key(late2) == key(late), (len(kept_late), made_p))

        class StoppedP(LiveP):                                       # a run with nothing to decide past its candles, under data that reaches further: an instrument whose life ended
            def latest(self):
                return end_of(days[290]["date"])
        made_p.clear()
        go_s = lambda: piece(("piece", "stopped"), make_p, StoppedP(src, cal, end_of(days[250]["date"])), first_p, reach_of(280), read_id_p, root=root_p, store=store_p)
        stopped = go_s()
        last_at = load(("piece", "stopped"), root_p)["stages"][-1]["at"]
        stands_at_decision = last_at == stopped.prev
        moved_at[0] = reach_of(270)                                  # a cell past its last decision moved: nothing it read
        _MEM.clear()
        stopped2 = go_s()
        chk("A STAGE STANDS AT ITS LAST DECISION: what it read ends there, so a cell moved past the run's last decision neither makes it nor writes it again",
            stands_at_decision and len(made_p) == 1 and key(stopped2) == key(stopped) and load(("piece", "stopped"), root_p)["stages"][-1]["at"] == last_at, (stands_at_decision, made_p, XT.wall(last_at), XT.wall(stopped.prev)))
        # MEMORY HOLDS A PIECE'S NEWEST STAGE (_head) while its run is kept: continued from it, the older stages kept on disk; that one moved, the older read from disk
        moved_at[0] = None
        made_p.clear()
        go_h = lambda i_, re_: piece(("piece", "held"), make_p, LiveP(src, cal, end_of(days[i_]["date"])), first_p, reach_of(re_), read_id_p, root=root_p, store=store_p)
        with holding() as run_h:                                      # the run made from it, kept
            go_h(250, 240)
        disk_h = lambda: _from_disk(("piece", "held"), root_p)["stages"]
        n_disk0 = len(disk_h())
        in_mem = load(("piece", "held"), root_p)
        head_only = in_mem.get("head") is True and len(in_mem["stages"]) == 1 and in_mem["stages"][0]["at"] == disk_h()[-1]["at"]
        with holding() as run_h2:
            on_h = go_h(290, 280)                                     # a laying: continued from the head, new stages kept beside the older ones on disk
        ats_h = [st["at"] for st in disk_h()]
        kept_beside = len(ats_h) >= n_disk0 and all((ats_h[-1] - ats_h[i_]) >= 1.9 * (ats_h[-1] - ats_h[i_ + 1]) for i_ in range(len(ats_h) - 2)) and key(on_h) == whole_to(290)
        moved_at[0] = reach_of(279)                                   # the newest stage memory holds no longer holds: a stage before it, read from disk
        with holding() as run_h3:
            on_h3 = go_h(291, 281)
        older_read = key(on_h3) == whole_to(291) and len(made_p) == 1
        moved_at[0] = None
        del run_h, run_h2, run_h3
        chk("MEMORY HOLDS A PIECE'S NEWEST STAGE: what a kept run holds of an entry is its run at the laid cells' end alone; a laying continues from it and keeps its new stages beside the older ones on disk, halving as before; a cell moved under that stage reads an older one from disk - made once, fill for fill the whole run",
            head_only and kept_beside and older_read, (head_only, kept_beside, older_read, n_disk0, len(ats_h), made_p))
        moved_at[0] = None
        chk("A PIECE OF A LARGER RUN IS KEPT BY WHAT IT READ: made once, fill for fill the whole run; stages at distances that halve toward the laid cells' end; continued from the newest that stands; a cell moved near the end re-steps from the stage before it, no making; one before them all makes it again; every time the same fills",
            made_whole and halving and continued and near and start_over, (made_p, made_whole, halving, continued, near, start_over, len(ats)))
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

        def files(self):
            return set()

    class SeenTape(TL.TapeSource):
        def records(self, name):
            return [SeenAt(r) for r in TL.TapeSource.records(self, name)]

    class LiveS(TL.Truncated):
        def latest(self):
            return self._cut

        def files(self):
            return set()
    rng_s, FINE_s = random.Random(11), XT.size_named(1, "minute")       # a session's minutes beside its day: a decision a minute before the close reads the candle so far
    days_s, fine_s, px_s = [], [], 100.0
    for d_ in cal.dates[k0:k0 + 120]:
        dy_, mm_ = TL.synth_day(cal, d_, px_s, rng_s)
        days_s.append(dy_)
        fine_s += mm_
        px_s = dy_["c"]
    tape_s = SeenTape({"T": [(DAY, days_s), (FINE_s, fine_s)]})
    ex_c = E.Execution("at_close", "at_close", "replaced")
    make_s = lambda: [S.Run(SS.Swing("T", "swturnwigtrailwigre", [2, 0.5], 1, ex_c, DAY), ["T"], cal)]
    made_s = []

    def make_one():
        made_s.append(1)
        return make_s()[0]

    def fresh(upto):
        r_ = make_s()[0]
        r_.go(LiveS(tape_s, cal, end_of(days_s[upto]["date"])))
        return key(r_)
    post_s = XT.day_parts(cal)[3]
    d_s = days_s[0]["date"]
    half_s, hour_s = XT.et(d_s, "16:00") - XT.et(d_s, "15:30"), XT.et(d_s, "17:00") - XT.et(d_s, "16:00")   # durations read off the wall clock
    pick = None
    for i_ in range(100, 20, -1):                                       # a session whose decision a minute before its close changes the fills, the latest such
        k_ = cal.index(days_s[i_]["date"])
        whole_k = fresh(110)
        seen_cap[k_] = cal.close(days_s[i_]["date"]) - half_s         # seen only to half an hour before its close
        short_k = fresh(110)
        seen_cap.clear()
        if whole_k != short_k:
            pick = i_
            break
    root_s, store_s = Path(tempfile.mkdtemp(prefix="orchard-seen-")) / "runs", None
    R_s = RS_s.Reads({"buy": [], "sell": []}, ["T"], DAY)
    stubs_was = (C.records_seen, C.store_records)
    C.records_seen = lambda t_, size_, a_, b_: C.seen_of(tape_s.records(t_), size_, cal, a_, b_)
    C.store_records = lambda t_, *a_, **k_: tape_s.records(t_)
    read_s = lambda t_: R_s._seen_read("T", int(t_))
    reach_s = lambda i_: XT.stretch(cal, days_s[i_]["date"], None)[0]
    first_s = XT.stretch(cal, days_s[0]["date"], None)[0]
    go_s = lambda i_, re_: piece(("piece", "seen"), make_one, LiveS(tape_s, cal, end_of(days_s[i_]["date"])), first_s, reach_s(re_), read_s, root=root_s, store=store_s)
    try:
        k_p = cal.index(days_s[pick]["date"])
        seen_cap[k_p] = cal.close(days_s[pick]["date"]) - half_s
        go_s(106, 104)                                                  # made with the session seen short: its decision before the close not made
        newest = _from_disk(("piece", "seen"), root_s)["stages"][-1]
        seen_cap[k_p] = int(post_s[k_p]) + hour_s                      # the session asked again: seen whole now
        refused = newest["read"] != read_s(newest["at"])
        as_kept = S.Run.loads(newest["run"])                             # the newest stage continued as if nothing moved
        as_kept.go(LiveS(tape_s, cal, end_of(days_s[110]["date"])))
        _MEM.clear()
        after = go_s(110, 106)
        made_after_moved = len(made_s)
        newest2 = _from_disk(("piece", "seen"), root_s)["stages"][-1]
        k_w = cal.index(days_s[pick + 2]["date"])                       # a session already seen whole, asked again a day later
        seen_cap[k_w] = int(post_s[k_w + 1]) + hour_s
        held_id = newest2["read"] == read_s(newest2["at"])
        _MEM.clear()
        again = go_s(111, 106)
    finally:
        C.records_seen, C.store_records = stubs_was
        seen_cap.clear()
        import shutil as _sh_s
        _sh_s.rmtree(root_s.parent, ignore_errors=True)
    chk("A STAGE IS KEPT BY WHAT IT READ OF SEEN (the cap exact: a stage only compared a session's seen with moments inside it and at or before its own): a session seen short under a run deciding a minute before each close, "
        "then seen whole - the newest stage refused, the run continued from an older one equal to the fresh make fill for fill, nothing made again; continued from the refused stage it would not be",
        pick is not None and refused and key(after) == fresh(110) and key(as_kept) != fresh(110) and made_after_moved == 1, (pick, refused, made_s, key(as_kept) != fresh(110)))
    chk("...a session already seen whole, asked again a day later: the identity holds, the newest stage continued, nothing made again - the fresh make fill for fill",
        held_id and key(again) == fresh(111) and len(made_s) == 1, (held_id, made_s))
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
        seq0 = cs.fix_seq(store)
        cs.log_fix(DAY, "T", days[295]["date"], store)
        day_at = XT.stretch(cal, days[295]["date"], None)[0]
        chk("A KEPT ENTRY HOLDS BY THE MOMENT IT STANDS AT: a fix of a session already read at its close does not hold, wherever that moment lies; one kept before the session began holds",
            not holds({"keep_at": end_of(days[295]["date"]), "seq": seq0, "files": {(DAY, "T")}}, cal, store) and holds({"keep_at": day_at, "seq": seq0, "files": {(DAY, "T")}}, cal, store)
            and not holds({"keep_at": end_of(days[295]["date"]) + 2 * 86400 * 10 ** 9, "seq": seq0, "files": {(DAY, "T")}}, cal, store))
        cs.log_fix(DAY, "T", days[296]["date"], store)              # a correction inside the newest days: after the kept moment (BACK days before the last)
        go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix after the kept day: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "U", days[10]["date"], store)               # a correction of a file it never read
        go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)
        chk("a fix of a file it never read: the kept run still holds", len(made) == 1, len(made))
        cs.log_fix(DAY, "T", days[10]["date"], store)               # Polygon corrects an old session it read
        r4 = go("rig", mk, Live(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        chk("a fix of a file it read, before the kept day: it starts again from the first candle", len(made) == 2 and key(r4) == key(full), len(made))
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
        stated = lambda: go("stated", mk, Stated(src, cal, end_of(days[299]["date"])), root=root, store=store)[0]
        stated()
        made_first = len(made)
        r5 = stated()
        chk("...a series that reads as it did: the kept run continues", made_first == 1 and len(made) == 1 and key(r5) == key(full), len(made))
        chk("...and it knows what it read: the series through its door, at its size", load("stated", root)["read"] == {("T", DAY)} and load("stated", root)["reads"] == {("T", DAY): ["the world as it was"]}, load("stated", root)["read"])
        was_entry = load("stated", root)
        put("stated", {k_: v_ for k_, v_ in was_entry.items() if k_ not in ("read", "reads")}, root)
        _MEM.clear()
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
        chk("...A WAIT ON ANOTHER'S MAKING IS NAMED: the second ask says in its line that it waited on a run another ask is making, as long as it waited; the first, which made it, says no such wait",
            waits.get("second", {}).get("a run another ask is making", 0) >= 0.5 and "a run another ask is making" not in waits.get("first", {}), waits)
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
