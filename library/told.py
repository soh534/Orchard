"""WHAT WAS READ OF FILES, LEFT FOR THE NEXT PROCESS. A program that keeps many files asks of each what it holds, and the answer is the file's until
somebody writes it; the disk says that without the file being opened: the moment it was last written and its length, the disk's WORD of it.
fileio.under_word is that rule inside one process: what was read of a file, kept under its word. This is the same keeping for the processes
after it: a Told is what under_word keeps in, and its table on the disk is read by the next one. The candle store's files of each size
(candle_store._told) and the candle archive's packs of each size (candles_archive._told) each have one.

  Told(home, stem, of, code, pack, unpack)   what was read of the files in the folder `of`; its table stands in the folder `home` under `stem`. `code`:
                                the identity of the code that reads the files. The table's name says both, so a table of another folder, or of what other
                                code read, is another table, and two programs never undo each other's. `pack` makes bytes of an answer, `unpack`
                                the answer of them
  fileio.under_word(t, name, word, read)     the one way it is asked and told: a file is opened only when its word moved since it was last read
  t.was(name)                   what an earlier version of the file said, for an owner that can prove it against the file (a pack only ever
                                grows); None: nothing
  t.drop(name)                  what is known of a file is not so any more, for a cause that is not the file's
  t.keep()                      what this process learned left in the table, for the next

A WORD IS BELIEVED IN ONE RUN OF THE SYSTEM. A file is written without waiting for the disk, so after a power cut its folder may say the one and
its bytes be another: a word noted before the system started again is no word now, and where the system does not say which run it is
(procs.system_started) none ever is.

THE TABLE IS ONLY EVER ADDED TO: a record a file, checked whole (its own crc), the newest of a name the one that counts - so leaving what moved
costs what moved. A record not whole ends it: what follows is not known and is learned again. Once more than half of it is records a newer one
took the place of it is written again whole, beside itself and put there at once. It is read at the first ask, and what others added since at a
keep; no handle on it is held. A table that is missing, or cannot be read, is nothing known.

Its rig is the candle archive's (candles_archive.py)."""
import hashlib
import os
import struct
import threading
import time
import zlib
from pathlib import Path

import fileio
import procs

SPARE = 1 << 20                                   # bytes of records no longer counted a table may hold beside as many again as those that are
STOOD = 30 * 86400                                # s: a table of this folder under other code, not written for so long, is no running program's
_MAGIC = b"TLD1"
_HEAD = struct.Struct("<4sIIIqqq")                # the mark, the check of all that follows it, the name's bytes, the answer's, the word (the moment, the length), the run of the system


def _record(name, word, run, raw):
    n = name.encode("utf-8")
    rest = _HEAD.pack(_MAGIC, 0, len(n), len(raw), word[0], word[1], run)[8:] + n + raw
    return struct.pack("<4sI", _MAGIC, zlib.crc32(rest)) + rest


class Told:
    """What was read of one folder's files (see the module's doc); safe across threads and processes."""

    def __init__(self, home, stem, of, code, pack, unpack):
        under = hashlib.sha256(("%s\n%s" % (Path(of).resolve(), code)).encode("utf-8")).hexdigest()[:16]
        self.path, self.stem, self.pack, self.unpack = Path(home) / ("%s~%s.told" % (stem, under)), stem, pack, unpack
        self.run = procs.system_started()
        self._known, self._new = None, set()          # name -> (its word, the run it was noted in, the answer's bytes, the length of its record), None before the table is read; the names learned here and not yet in it
        self._end, self._file = 0, None               # how far the table was read, and which file it was
        self._lock = threading.RLock()

    def _all(self):
        if self._known is None:
            self._known = {}
            try:
                self._catch_up()
            except OSError:                           # another program held it: nothing known, and a keep that cannot read it either raises
                pass
        return self._known

    def get(self, name):
        """(the word, the answer) last noted in this run of the system, else None: what fileio.under_word looks at."""
        with self._lock:
            e = self._all().get(name)
        return None if e is None or self.run is None or e[1] != self.run else (e[0], self.unpack(e[2]))

    def __setitem__(self, name, noted):
        word, raw = tuple(noted[0]), self.pack(noted[1])
        with self._lock:
            e = (word, self.run or 0, raw)
            if self._all().get(name, ())[:3] != e:
                self._known[name] = e + (_HEAD.size + len(name.encode("utf-8")) + len(raw),)
                self._new.add(name)

    def was(self, name):
        with self._lock:
            e = self._all().get(name)
        return None if e is None else self.unpack(e[2])

    def drop(self, name):
        with self._lock:
            self._all().pop(name, None)
            self._new.discard(name)

    def _catch_up(self):
        """What was added to the table since it was last read here (all of it, when another file stands at its name); what was learned here since stands over it."""
        try:
            st = fileio.stat(self.path)
        except FileNotFoundError:
            self._end, self._file = 0, None
            return
        if st.st_ino != self._file or st.st_size < self._end:
            self._end = 0
        raw = b""
        if st.st_size > self._end:
            with fileio.open_read(self.path) as fh:
                fh.seek(self._end)
                raw = fh.read()
        self._file, pos = st.st_ino, 0
        while pos + _HEAD.size <= len(raw):
            magic, crc, n, v, at, length, run = _HEAD.unpack_from(raw, pos)
            a = pos + _HEAD.size
            if magic != _MAGIC or a + n + v > len(raw) or zlib.crc32(memoryview(raw)[pos + 8:a + n + v]) != crc:
                break
            name = raw[a:a + n].decode("utf-8")
            if name not in self._new:
                self._known[name] = ((at, length), run, raw[a + n:a + n + v], _HEAD.size + n + v)
            pos = a + n + v
        self._end += pos

    def keep(self):
        with self._lock:
            if not self._new:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with fileio.FileLock(self.path.parent / (self.stem + ".told.lock")):
                self._catch_up()
                again = self._file is None or self._end + sum(self._known[n][3] for n in self._new) > 2 * sum(e[3] for e in self._known.values()) + SPARE
                raw = b"".join(_record(n, *self._known[n][:3]) for n in (self._known if again else self._new))
                if again:
                    tmp = fileio.tmp_of(self.path)
                    with open(tmp, "wb") as fh:
                        fh.write(raw)
                    fileio.replace(tmp, self.path)
                    self._end, self._file = len(raw), os.stat(self.path).st_ino
                    for p in self.path.parent.glob(self.stem + "~*.told"):
                        if p != self.path and time.time() - p.stat().st_mtime > STOOD:
                            fileio.remove(p)
                else:
                    with open(self.path, "r+b") as fh:
                        fh.truncate(self._end)        # a record a writer left part done: nothing added after it would be read
                        fh.seek(self._end)
                        fh.write(raw)
                    self._end += len(raw)
                self._new.clear()
