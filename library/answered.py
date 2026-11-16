"""WHO ANSWERED A CANDLE, WRITTEN BY THE ANSWERER. A kept derivation is keyed by every read its making made, each by the
identity its owner gives it: a candle the world holds by the world's digest of its cells, a candle the store answered by the store's own
clock (the fix log) for the file it came from. Who answered is known only where the answer is given - a reader can be wrong about it, and
a reader added later would record nothing - so the answerers write here and nobody else: the world's held cells (world.held_read) and a
record's read (candles: a stored record is the store, with its files; a line kept in memory answers by its own reads). This module is
beneath both: it imports nothing of the app, and kept reads it. A size is carried here as the value it is, never read.

  with recording() as rec:          the answers given on this context while it runs are in `rec` (a making nests: an outer one sees what
                                    an inner one was answered)
  world(name, size, end)            the world answered `name`'s candles of `size` through the moment `end`
  store(name, size, t0, t1, files)  a stored record answered `name`'s candles of `size` over the moments [t0, t1), read from `files`
  line(name, size, t0, t1)          candles kept in memory answered (a line made of other candles, a tape): their identity is the
                                    line's own (its record's reads), and `name` is the series it was read as
  kept(key)                         a derivation kept under its own key answered (a run read from its memo): its identity is that key
  taken(rec)                        a value made once and read again carries the record of the answers it was made from: reading it adds
                                    that record to every one collecting here
  on() / within(on_, fn, *a)        work handed to another thread runs inside the records of the making it belongs to
  current()                         the innermost record collecting here (a value made here stores it)

Run: python answered.py (rigs)."""
import contextvars
import threading
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

_ON = contextvars.ContextVar("answered", default=())


class Record:
    """THE ANSWERS A MAKING WAS GIVEN: world {(name, size): the furthest end the world answered through}; store {(name, size): [the
    earliest moment, the latest moment, {files}]}; line {(name, size): [the earliest moment, the latest]}; kept {the keys of kept
    derivations read} - merged as they come, from any thread working for the making."""
    __slots__ = ("world", "store", "line", "kept", "_lock", "__weakref__")

    def __init__(self):
        self.world = {}
        self.store = {}
        self.line = {}
        self.kept = set()
        self._lock = threading.Lock()

    def _kept(self, key):
        with self._lock:
            self.kept.add(key)

    def _line(self, name, size, t0, t1):
        with self._lock:
            k = (name, size)
            got = self.line.get(k)
            if got is None:
                self.line[k] = [t0, t1]
            else:
                got[0], got[1] = min(got[0], t0), max(got[1], t1)

    def _world(self, name, size, end):
        with self._lock:
            k = (name, size)
            self.world[k] = max(self.world.get(k, end), end)

    def _store(self, name, size, t0, t1, files):
        with self._lock:
            k = (name, size)
            got = self.store.get(k)
            if got is None:
                self.store[k] = [t0, t1, set(files)]
            else:
                got[0], got[1] = min(got[0], t0), max(got[1], t1)
                got[2] |= set(files)

    def add(self, other):
        """Every answer `other` holds, merged into this record."""
        if other is None or other is self:
            return
        with other._lock:
            w = dict(other.world)
            s = {k: (v[0], v[1], set(v[2])) for k, v in other.store.items()}
            ln = {k: (v[0], v[1]) for k, v in other.line.items()}
            kp = set(other.kept)
        for k in kp:
            self._kept(k)
        for (n, z), e in w.items():
            self._world(n, z, e)
        for (n, z), (t0, t1, f) in s.items():
            self._store(n, z, t0, t1, f)
        for (n, z), (t0, t1) in ln.items():
            self._line(n, z, t0, t1)

    def snapshot(self):
        """(world, store, line, kept) as they stand: plain values a kept entry can hold."""
        with self._lock:
            return dict(self.world), {k: (v[0], v[1], frozenset(v[2])) for k, v in self.store.items()}, {k: (v[0], v[1]) for k, v in self.line.items()}, frozenset(self.kept)


class recording:
    """`with recording() as rec:` - the answers given on this context meanwhile are in rec."""

    def __enter__(self):
        self.rec = Record()
        self._tok = _ON.set(_ON.get() + (self.rec,))
        return self.rec

    def __exit__(self, *exc):
        _ON.reset(self._tok)
        return False


def current():
    """The innermost record collecting on this context, or None."""
    on_ = _ON.get()
    return on_[-1] if on_ else None


def world(name, size, end):
    for r in _ON.get():
        r._world(name, size, int(end))


def store(name, size, t0, t1, files):
    for r in _ON.get():
        r._store(name, size, int(t0), int(t1), files)


def line(name, size, t0, t1):
    for r in _ON.get():
        r._line(name, size, int(t0), int(t1))


def kept(key):
    for r in _ON.get():
        r._kept(key)


def taken(rec):
    """A value made once and read again: its record is added to every one collecting here."""
    if rec is None:
        return
    for r in _ON.get():
        r.add(rec)


def on():
    """The records collecting here, to hand with work to another thread (within)."""
    return _ON.get()


def within(on_, fn, *a, **k):
    """Run fn on this thread inside the records `on_` (on(), captured where the work was handed off)."""
    tok = _ON.set(tuple(on_))
    try:
        return fn(*a, **k)
    finally:
        _ON.reset(tok)


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    whole, fine = ("a size", 1), ("a size", 2)                    # sizes are carried, never read: any two values
    with recording() as outer:
        world("A", whole, 100)
        with recording() as inner:
            store("A", fine, 10, 20, {(fine, "A")})
            world("A", whole, 200)
        store("B", fine, 5, 8, {(fine, "B")})
    chk("THE ANSWERS ARE WRITTEN WHERE THEY ARE GIVEN: an inner making holds what it was answered, an outer one everything answered while it ran",
        inner.world == {("A", whole): 200} and set(inner.store) == {("A", fine)} and outer.world == {("A", whole): 200} and set(outer.store) == {("A", fine), ("B", fine)},
        (inner.world, inner.store, outer.world, outer.store))
    world("C", whole, 1)
    chk("...no record collecting, nothing is written anywhere", current() is None)
    made = Record()
    with recording() as first:
        store("D", fine, 1, 2, {(fine, "D")})
        made.add(first)
    with recording() as second:
        taken(made)                                               # the value made by the first making, read again
    chk("A VALUE REUSED CARRIES ITS READS: a second making that reads a value the first made holds the answers it was made from", ("D", fine) in second.store, second.store)
    with recording() as third:
        got = []
        on_ = on()
        t_ = threading.Thread(target=lambda: within(on_, lambda: (store("E", fine, 3, 4, {(fine, "E")}), got.append(1))))
        t_.start()
        t_.join()
    chk("WORK HANDED TO ANOTHER THREAD RUNS INSIDE THE MAKING'S RECORD: its answers are the making's", ("E", fine) in third.store and got == [1], third.store)
    with recording() as fourth:
        t2 = threading.Thread(target=lambda: store("F", fine, 3, 4, {(fine, "F")}))
        t2.start()
        t2.join()
    chk("...a thread not handed the record writes nothing into it (the context does not travel by itself: the hand-off carries it)", not fourth.store, fourth.store)
    with recording() as fifth:
        kept(("a run", "its key"))
    with recording() as sixth:
        taken(fifth)
    chk("A DERIVATION READ BY ITS KEY IS ANSWERED BY THAT KEY: the key is in the record, and travels with it", ("a run", "its key") in sixth.kept and fifth.snapshot()[3] == frozenset({("a run", "its key")}), sixth.kept)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
