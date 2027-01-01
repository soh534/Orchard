"""THE ONE WAY A FILE IS WRITTEN WHOLE (2026-10-03, the cleanup's I/O step): a temp file beside the destination, then an atomic replace -
a crash mid-write never leaves a half file (the 2026-07-07 watchlist data-loss mode), and two writers never read each other's halves.
On Windows a replace is refused while another process holds the destination open (a reader mid-read, another writer mid-replace) with
PermissionError for milliseconds (2026-09-22: 11 of 24,384 identity-ledger replaces met each other) - it is tried again for up to two
seconds; after that it is a real failure and raises. The temp name carries the process and the thread, so two writers never share one.

  replace(tmp, dest)            the commit of a file that has versions: the newest stands
  lay_once(tmp, dest)           the commit of a file whose name says what it holds: laid if absent, never replaced
  open_read / read_bytes / read_text / read_json / stat - the read side: a file another process replaces whole, met mid-replace, tried again
  under_word(kept, key, word, read)   what was read of a file, kept under the disk's word of it and read again when the word moved
  write_text(path, text)        text, utf-8
  write_json(path, obj, **kw)   JSON (json.dumps keywords pass through)
  write_bytes(path, data)
  FileLock(path)                one writer across processes: a lock file held for a block (the candle archive's appends, the minute store's)
  said(path)                    what a lock's holder says beside its lock (FileLock.say: a kept build's progress)
  remove(path)                  a file removed, a reader's momentary refusal tried again as a replace is
  held(path)                    whether a lock file is held now, asked without waiting (a kept build's askers in other processes: kept.one)
  folder_lock(path)           one writer at a time for every store in path's folder, held over a whole read, change and write (the saved work)

Run: python fileio.py"""
import json
import os
import sys
import threading
import time
from pathlib import Path


class Refused(PermissionError):
    """A FILE ANOTHER PROCESS HELD PAST THE WAIT (a replace, a removal or a read refused for two seconds): born of the moment, not of what was
    asked - an ask that failed on it is asked again (transient)."""
    transient = True


def _held_past(fn, what):
    """fn() tried again while another process holds the file (PermissionError) for up to two seconds; past that, Refused, saying `what`."""
    for attempt in range(20):
        try:
            return fn()
        except PermissionError as e:
            if attempt == 19:
                raise Refused("%s: another process held it past two seconds (%s)" % (what, e)) from e
            time.sleep(0.1)


def remove(path):
    """A file removed whole, as a replace is: on Windows a reader holding it open refuses the removal for a moment - tried again for up to two
    seconds, then a failure of the moment that raises (Refused, never swallowed)."""
    _held_past(lambda: os.unlink(path), "removing %s" % path)


def replace(tmp, dest):
    _held_past(lambda: os.replace(tmp, dest), "replacing %s" % dest)


def lay_once(tmp, dest):
    """A FILE WHOSE NAME SAYS WHAT IT HOLDS HAS NO SECOND VERSION, SO NOTHING REPLACES IT (2026-12-30: four processes made one membership
    file in the same second, and one of them opened it while another replaced it by the same bytes - refused, the refresh's pass failed): the
    whole file at `tmp` takes the name `dest` if nothing has it; where the name stands, the file there is the one. tmp's own name is gone
    either way. The name is given as a second name of the written file (a hard link), never by a move: a move holds the file for removal
    until it ends, so on Windows a reader opening the name the instant it appears is refused even where nothing stood before (measured: 166 of
    750 opens after a move that never replaces, none after a link). So a plain open of such a file meets no writer. -> whether this
    writer's file is the one."""
    try:
        _held_past(lambda: os.link(tmp, dest), "laying %s" % dest)
        return True
    except FileExistsError:
        return False
    finally:
        remove(tmp)


def _again(fn):
    """A READ OF A FILE ANOTHER PROCESS REPLACES WHOLE (2026-10-07: a reader of the minute store's manifest met the live server's replace -
    reproduced, 32 PermissionErrors in 6 s of reads beside a writer): on Windows the reader meets the replace for milliseconds - tried again
    for up to two seconds, as the replace itself is; after that it is a failure of the moment and raises (Refused)."""
    return _held_past(fn, "reading a file")


def open_read(path, buffering=-1):
    """The file opened to read, in bytes, for a reader of a part of it (the caller closes it): the open is the moment a replace is met."""
    return _again(lambda: open(path, "rb", buffering))


def open_held(path, append=False):
    """A FILE HELD OPEN THAT STOPS NO ONE (2026-11-06, the store's fix log, read through one handle for a process's life): on Windows
    opened sharing read, write and delete, so another process still appends to it, cuts it or deletes it - the name goes at once and another file
    may take it, and the holder has the file it holds until it opens the name again (a replace over the name is refused while it is held). Elsewhere a plain open is all of that already. `append`: held to
    append instead of to read, the file made where there is none - unbuffered, so each write is the file's before it returns, and lands after
    whatever any process wrote before it. A log appended to often is held so: what watches the files of this machine may read a file through
    when a writer closes it (2027-01-01: 0.44 s at every close of a text of 6 MB and more, in a process it watches), and a held one is closed once."""
    if os.name != "nt":
        return open(path, "ab" if append else "rb", 0 if append else -1)
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    access, where = (0x4 | 0x80 | 0x100000, 4) if append else (0x80000000, 3)            # to append and nothing else, the file made where there is none; to read, the file as it exists
    h = k32.CreateFileW(str(path), access, 0x1 | 0x2 | 0x4, None, where, 0x80, None)   # sharing read, write and delete
    if h is None or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    if append:
        return os.fdopen(msvcrt.open_osfhandle(h, os.O_WRONLY | os.O_APPEND | os.O_BINARY), "ab", 0)
    return os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY), "rb")


def read_bytes(path):
    return _again(lambda: Path(path).read_bytes())


def read_text(path, encoding="utf-8"):
    return _again(lambda: Path(path).read_text(encoding=encoding))


def read_json(path):
    return json.loads(read_text(path))


def stat(path):
    return _again(lambda: Path(path).stat())


TICK = 1_000_000_000                              # ns: a file written this lately may be written again inside one tick of the disk's clock, its length the same - its word is not yet its own


def under_word(kept, key, word, read):
    """WHAT WAS READ OF A FILE, READ AGAIN ONLY WHEN THE DISK'S WORD OF IT MOVED: read()'s answer, kept in `kept` under `word` - (the moment the file was last
    written, its length), taken before this is asked. What is read of a file written within the last TICK is answered and not kept."""
    hit = kept.get(key)
    if hit is not None and hit[0] == word:
        return hit[1]
    at = time.time_ns()
    got = read()
    if at - word[0] > TICK:
        kept[key] = (word, got)
    return got


_ME = []                                          # this process as procs says it (its pid and its moment), read once


def tmp_of(path):
    """THE ONE NAME OF A FILE BEING WRITTEN: <name>.<the writer, its pid and its moment>.<its thread>.tmp - unique to the writer, and its
    writer can be told from any other process that later holds its pid (procs.heard / running: a sweep judges a stopped writer by it)."""
    if not _ME:
        import procs
        _ME.append(procs.said(procs.me()))
    return Path(path).with_name("%s.%s.%d.tmp" % (Path(path).name, _ME[0], threading.get_ident()))


_tmp = tmp_of


def in_flight(path):
    """A WRITE UNDER WAY (2026-11-06, the backup committed heartbeats' part-written files and failed when one went at its rename): a file named as one being written - _tmp's,
    and every writer's here that names its part-written file so - is never a saved fact; whoever copies the machine takes the file it becomes."""
    return Path(path).suffix == ".tmp"


def write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp(path)
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    replace(tmp, path)


def write_text(path, text):
    write_bytes(path, text.encode("utf-8"))


def write_json(path, obj, **kw):
    write_text(path, json.dumps(obj, **kw))


WIRE = None                                       # what wraps a wait on another machine: a context of (the wait's name, its words for a pane) (derivations.waiting sets itself here)
WAITED = None                                     # who hears a lock's wait: (name, seconds) (derivations.waited sets itself here: an ask's log line names what it waited for)


COUNT_EVERY = 1.0                                 # seconds: A COUNT SAID TO OTHER PROCESSES is written at most this often - the refresh's work file, a kept making's
                                                  # lock words (kept._Making.step), a strategy making's turn (strategy._Turn); in its own process a count is read from memory


class Held(RuntimeError):
    """A LOCK ANOTHER PROCESS HELD PAST THE WAIT: born of the moment, not of what was asked - an ask that failed on it is asked again (transient)."""
    transient = True


class FileLock:
    """ONE WRITER ACROSS PROCESSES (2026-09-28 in the minute store; 2026-10-08 the one lock, the candle archive's too): a lock file beside
    what it guards, held for a block - the live server, a verify instance (the gate's suite) and a fill share the price data. Windows:
    msvcrt.locking on the first byte, retried until held (up to a minute: a guarded write takes milliseconds). A lock held over a long making
    (tables.py) is waited on without a limit: `wait` None, `check` called at each try (a cancelled ask raises there and stops waiting).
    ITS FILE IS WHERE PROCESSES MEET (2026-12-16): letting go removes nothing - the file stands as long as what it guards stands, and goes
    with that (a kept file's lock: keeper). Its open is tried again while a removal refuses it for a moment (_held_past), as every read here."""
    def __init__(self, path, wait=60.0, check=None):
        self.path = Path(path)
        self.fh = None
        self.wait, self.check = wait, check

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = _held_past(lambda: open(self.path, "a+b"), "opening the lock %s" % self.path)
        t0 = time.perf_counter()
        if os.name == "nt":
            import msvcrt
            t0 = time.time()
            while True:
                try:
                    self.fh.seek(0)                   # THE LOCK IS THE FILE'S FIRST BYTE, whatever the holder says after it (say): an append handle stands at the end
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                    if WAITED is not None:
                        WAITED("the file lock " + self.path.stem, time.perf_counter() - t0)
                    break
                except OSError:
                    pass
                try:
                    if self.check is not None:
                        self.check()
                    if self.wait is not None and time.time() - t0 > self.wait:
                        raise Held("the lock %s was not released in %d s" % (self.path, self.wait))
                except BaseException:
                    self.fh.close()
                    raise
                time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        return self

    def say(self, text):
        """THE HOLDER'S WORDS, IN THE LOCK'S OWN FILE (a kept build's progress, kept.one): written after the lock's byte, read by anyone
        (said) - no second file, so nothing a reader holds open can keep them; the lock's end clears them."""
        data = text.encode("utf-8")
        self.fh.truncate(1)                       # through the holding handle: the lock's byte is the holder's to lay (another handle is refused it)
        self.fh.write(data)                       # appended after it
        self.fh.flush()
        self._said = True

    def __exit__(self, *a):
        try:
            if getattr(self, "_said", False):
                self.say("")
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
        return False


def folder_lock(path, wait=60.0):
    """ONE WRITER AT A TIME FOR A FOLDER OF STORES (every server on the machine's data writes the one saved work - its strategies,
    mixes, lines and watchlist - and two saves at once must lose neither): the lock of the folder holding `path`, held over a whole read, change and
    write. One lock for every store in the folder, so a save that checks another store (a mix's sleeves among the saved strategies, a line nothing
    names) checks it as it stands."""
    return FileLock(Path(path).parent / "writing.lock", wait=wait)


def said(path):
    """What the holder of the lock file at `path` says now (FileLock.say), or None: nothing said, or no file. Its open is tried again while
    a removal refuses it for a moment (_again: the keeper removes a kept file's lock with the kept file)."""
    try:
        with _again(lambda: open(path, "rb")) as fh:
            fh.seek(1)
            data = fh.read()
    except FileNotFoundError:
        return None
    return data.decode("utf-8", "replace") or None


def held(path):
    """Is the lock file at `path` held now (FileLock) - by another process, or by another handle of this one? Asked without waiting and
    without holding it: a lock found free is let go at once. A file that is not there, or one being removed this instant, is held by nobody."""
    try:
        fh = open(path, "r+b")
    except (FileNotFoundError, PermissionError):
        return False
    try:
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


ROLL_AT = 5_000_000                                           # bytes: a rolling log keeps one previous file of about this size


def roll(path, limit=ROLL_AT):
    """A ROLLING LOG'S TURN (2026-10-03, one rule for every log - the supervisor's, the trader's, the gateway's Java output): past `limit`
    bytes the file becomes <name>.1 (the previous one replaced) and the next line starts a new one."""
    path = Path(path)
    if path.exists() and path.stat().st_size > limit:
        replace(path, path.with_suffix(path.suffix + ".1"))


def append_line(path, line, limit=ROLL_AT):
    """One line appended to a rolling log (its folder made, the log rolled first when it is full)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    roll(path, limit)
    with open(path, "a", encoding="utf-8", errors="replace") as h:
        h.write(str(line).rstrip("\r\n") + "\n")


class LineLog:
    """A PROCESS'S OWN LOG (2026-11-05: a server outlives the supervisor's restart, so nothing may stand between it and its log): its print lines, each stamped and appended to a rolling log, whichever thread said them. Set as sys.stdout and sys.stderr."""

    def __init__(self, path, limit=ROLL_AT):
        self.path, self.limit, self.held = path, limit, threading.local()

    def write(self, text):
        buf = getattr(self.held, "text", "") + str(text)
        *lines, self.held.text = buf.split("\n")
        for line in lines:
            try:
                append_line(self.path, time.strftime("%Y-%m-%d %H:%M:%S ") + line, self.limit)
            except OSError:
                pass
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


def _selftest():
    import scratch
    fails = []
    d = Path(scratch.folder(prefix="orchard-fileio-"))
    p = d / "sub" / "a.json"
    write_json(p, {"x": 1})
    if json.loads(p.read_text(encoding="utf-8")) != {"x": 1}:
        fails.append("a JSON written whole, its folder made")
    write_text(p, "two")
    if p.read_text(encoding="utf-8") != "two" or [x.name for x in p.parent.iterdir()] != ["a.json"]:
        fails.append("rewritten in place, no temp file left")
    holder_fh = open(p, "rb")                                  # Windows: a reader holding the file - the replace waits for it, then lands
    t = threading.Timer(0.3, holder_fh.close)
    t.start()
    try:
        write_text(p, "three")
    except PermissionError:
        fails.append("a replace refused for a moment is tried again")
    t.join()
    if p.read_text(encoding="utf-8") != "three":
        fails.append("the retried replace landed")
    lg = d / "logs" / "x.log"
    for k in range(30):
        append_line(lg, "line %d" % k, limit=100)
    if not (lg.with_suffix(".log.1").exists() and lg.stat().st_size <= 100 + 10 and lg.read_text(encoding="utf-8").splitlines()[-1] == "line 29"):
        fails.append("a rolling log: past its limit it becomes .1 and the next line starts a new one")
    # ONE WRITER ACROSS PROCESSES (2026-10-08): another process holds the lock for 0.6 s; this one's block starts only after it let go
    import subprocess as _sp
    lk = d / "x.lock"
    holder = _sp.Popen([sys.executable, "-c", ("import sys, time; sys.path.insert(0, %r); import fileio\n"
                                                "with fileio.FileLock(%r):\n    print('held', flush=True); time.sleep(0.6)") % (str(Path(__file__).resolve().parent), str(lk))],
                       stdout=_sp.PIPE, text=True)
    holder.stdout.readline()
    t0 = time.time()
    with FileLock(lk):
        waited = time.time() - t0
    holder.wait()
    if waited < 0.3:
        fails.append("a lock another process holds is waited for (waited %.2fs)" % waited)
    # THE READ SIDE (2026-10-07): a read refused for a moment is tried again and returns; refused past two seconds it raises
    tries = []

    def _refused(k):
        def fn():
            tries.append(1)
            if len(tries) <= k:
                raise PermissionError("rigged")
            return "read"
        return fn
    if _again(_refused(3)) != "read" or len(tries) != 4:
        fails.append("a read refused three times is tried again and returns")
    tries.clear()
    try:
        _again(_refused(99))
        fails.append("a read refused past two seconds raises")
    except PermissionError as ex:
        if len(tries) != 20:
            fails.append("a read refused for good is tried 20 times, then raises")
        if not (isinstance(ex, Refused) and getattr(ex, "transient", False) is True):
            fails.append("a read refused past two seconds fails as born of the moment (Refused, transient): it raised %s" % type(ex).__name__)
    # ...and against a real writer: another process replacing the file whole for two seconds while it is read here - the plain reads
    # meet the replace (counted, to show the race was real), the read side never does
    import subprocess
    race = d / "race.json"
    write_json(race, {"k": -1})
    code = ("import sys, time; sys.path.insert(0, %r); import fileio; e = time.time() + 2.0; k = 0\n"
            "while time.time() < e:\n    fileio.write_json(%r, {'k': k, 'pad': 'x' * 20000}); k += 1") % (str(Path(__file__).resolve().parent), str(race))
    plain = 0
    w = subprocess.Popen([sys.executable, "-c", code])
    t_end = time.time() + 1.8
    while time.time() < t_end:
        try:
            race.stat(); json.loads(race.read_text(encoding="utf-8"))
        except PermissionError:
            plain += 1
        try:
            stat(race); read_json(race)
        except PermissionError:
            fails.append("a read beside a writer replacing the file met the replace")
            break
    w.wait()
    print("  race: plain reads refused %d times beside the writer; the read side 0" % plain)
    # A FILE LAID ONCE (lay_once): five processes make each of sixty names at the same moment and open it plainly the instant they have laid it -
    # no process meets an exception, one file of the five is the one, everyone reads its bytes whole, no part-written file stays. The same by a
    # move over the name (its loser's own refusal passed over) refuses some opens (the rig's own check: the race is real)
    def layers(word):
        home = d / ("laid-" + word.split(".")[-1])
        home.mkdir()
        code = ("import sys, time, os, json, mmap; sys.path.insert(0, %r); import fileio\n"
                "me, met, won, read = int(sys.argv[1]), [], 0, []\n"
                "print('ready', flush=True); t0 = float(sys.stdin.readline())\n"
                "maps = []\n"
                "def moved(tmp, p):\n"
                "    try:\n"
                "        os.replace(tmp, p); return True\n"
                "    except PermissionError:\n"
                "        os.unlink(tmp)\n"
                "for k in range(60):\n"
                "    p = os.path.join(%r, '%%d.bin' %% k); tmp = fileio.tmp_of(p)\n"
                "    with open(tmp, 'wb') as f:\n"
                "        f.write(bytes([me]) * 500000)\n"
                "    while time.time() < t0 + k * 0.03:\n"
                "        pass\n"
                "    try:\n"
                "        won += %s(tmp, p) is True\n"
                "        with open(p, 'rb') as f:\n"
                "            maps.append(mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ))\n"
                "        read.append([maps[-1][0], maps[-1][:].count(maps[-1][:1])])\n"
                "    except OSError as e:\n"
                "        met.append(str(e)); read.append(None)\n"
                "print(json.dumps([met, won, read]))\n") % (str(Path(__file__).resolve().parent), str(home), word)
        ps = [subprocess.Popen([sys.executable, "-c", code, str(n + 1)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for n in range(5)]
        for p_ in ps:
            p_.stdout.readline()
        at = time.time() + 0.3
        for p_ in ps:
            p_.stdin.write("%r\n" % at)
            p_.stdin.flush()
        outs = [json.loads(p_.communicate()[0]) for p_ in ps]
        return [m for o in outs for m in o[0]], sum(o[1] for o in outs), [o[2] for o in outs], sorted(x.name for x in home.iterdir() if x.suffix == ".tmp")
    met, won, read, left = layers("fileio.lay_once")
    one_whole = all(r[k] is not None and r[k] == read[0][k] and r[k][1] == 500000 for r in read for k in range(60))
    print("  laid once: %d of 300 opens refused, %d names won, %d part-written files left" % (len(met), won, len(left)))
    if met or won != 60 or not one_whole or left:
        fails.append("A FILE LAID ONCE: five processes laying each of sixty names at once meet no exception, one lays each, all read its bytes, no tmp stays (%d met: %s; %d won; one and whole %s; left %s)" % (len(met), met[:1], won, one_whole, left[:3]))
    met_r = layers("moved")[0]
    print("  ...the same by a move over the name: %d of 300 opens refused" % len(met_r))
    if os.name == "nt" and not met_r:
        fails.append("...the rig's own check: the same laid by a move over the name refuses some open (none was: the race was not met)")
    # ONE WRITER FOR A FOLDER OF STORES (2026-11-10): six processes each change one store of a folder fifteen times at once - under the folder's
    # lock every change is kept; the same without it loses some (the rig's own check: the race is real)
    def changers(locked):
        st = d / ("stores-%s" % locked)
        st.mkdir()
        write_json(st / "count.json", {})
        code = ("import sys; sys.path.insert(0, %r); import fileio, contextlib\n"
                "p = %r\n"
                "for k in range(15):\n"
                "    with (fileio.folder_lock(p) if %r else contextlib.nullcontext()):\n"
                "        got = fileio.read_json(p); got['%%s-%%d' %% (sys.argv[1], k)] = 1; fileio.write_json(p, got)\n") % (str(Path(__file__).resolve().parent), str(st / "count.json"), locked)
        ps = [subprocess.Popen([sys.executable, "-c", code, "w%d" % n]) for n in range(6)]
        for p_ in ps:
            p_.wait()
        return len(read_json(st / "count.json"))
    kept_locked, kept_bare = changers(True), changers(False)
    if kept_locked != 90:
        fails.append("ONE WRITER FOR A FOLDER OF STORES: six processes changing one store at once under the folder's lock keep all 90 changes (kept %d)" % kept_locked)
    if kept_bare >= 90:
        fails.append("...the rig's own check: without the lock some change is lost (kept %d of 90 - the race was not met)" % kept_bare)
    print("  one writer for a folder: %d of 90 kept under the lock, %d without it" % (kept_locked, kept_bare))
    # A LOCK'S FILE IS WHERE PROCESSES MEET (2026-12-16: a lock that removed its file on letting go made another process's open of it refused,
    # and /candles answered 500): four processes take and let go one lock for three seconds, each adding one to a count under it and saying
    # its words, pausing up to 20 ms between takings (the file then often held open by nobody, as between a server's asks: a taker that never
    # pauses keeps the file open and meets nothing); two more ask held and said of it every 2 ms or less. No process meets an exception, and
    # every count is kept. (On the lock that removed its file, 2026-12-16: two of the six raised PermissionError at its name.)
    meet = d / "meet"
    meet.mkdir()
    (meet / "count").write_text("0")
    lib = str(Path(__file__).resolve().parent)
    taker = ("import sys, time, random, traceback; sys.path.insert(0, %r); import fileio\n"
             "lk, cp, n, e = %r, %r, 0, time.time() + 3.0\n"
             "try:\n"
             "    while time.time() < e:\n"
             "        with fileio.FileLock(lk) as L:\n"
             "            L.say('taker %%s at %%d' %% (sys.argv[1], n))\n"
             "            with open(cp, 'r+') as f:\n"
             "                k = int(f.read()); f.seek(0); f.write(str(k + 1))\n"
             "        n += 1\n"
             "        time.sleep(random.random() * 0.02)\n"
             "    print('ok %%d' %% n)\n"
             "except BaseException:\n"
             "    print('raised after %%d: %%s' %% (n, traceback.format_exc().strip().splitlines()[-1]))\n") % (lib, str(meet / "x.lock"), str(meet / "count"))
    asker = ("import sys, time, random, traceback; sys.path.insert(0, %r); import fileio\n"
             "lk, n, e = %r, 0, time.time() + 3.0\n"
             "try:\n"
             "    while time.time() < e:\n"
             "        fileio.held(lk); fileio.said(lk); n += 1\n"
             "        time.sleep(random.random() * 0.002)\n"
             "    print('ok %%d' %% n)\n"
             "except BaseException:\n"
             "    print('raised after %%d: %%s' %% (n, traceback.format_exc().strip().splitlines()[-1]))\n") % (lib, str(meet / "x.lock"))
    ps = [subprocess.Popen([sys.executable, "-c", taker, "t%d" % k], stdout=subprocess.PIPE, text=True) for k in range(4)]
    ps += [subprocess.Popen([sys.executable, "-c", asker], stdout=subprocess.PIPE, text=True) for _k in range(2)]
    outs = [p_.communicate()[0].strip() for p_ in ps]
    took = sum(int(o_.split()[1]) for o_ in outs[:4] if o_.startswith("ok "))
    counted = int((meet / "count").read_text())
    print("  a lock's file where processes meet: %s; %d takings, %d counted" % (outs, took, counted))
    if not all(o_.startswith("ok ") for o_ in outs) or took != counted or took < 40:
        fails.append("A LOCK'S FILE IS WHERE PROCESSES MEET: four takers and two askers of one lock for three seconds meet no exception and keep every count (%s; %d takings, %d counted)" % (outs, took, counted))
    # A FILE REMOVED WHOLE: a reader holding it open refuses the removal for a moment - remove waits for it, then the file is gone
    rm = d / "removed.json"
    write_json(rm, {"x": 1})
    reader = open(rm, "rb")
    t = threading.Timer(0.3, reader.close)
    t.start()
    try:
        remove(rm)
    except PermissionError:
        fails.append("REMOVE: a removal refused for a moment by a reader holding the file is tried again")
    t.join()
    if rm.exists():
        fails.append("REMOVE: the retried removal landed - the file is gone")
    # THE LOCK IS THE FILE'S FIRST BYTE, AND THE HOLDER'S WORDS FOLLOW IT: held while held, by another handle too; what the holder says is read
    # by anyone (said), each say replacing the last; another locker waits on the first byte whatever the words made the file's end; the end clears them
    sl = d / "said.lock"

    def asked(fn):
        try:
            return fn()
        except OSError as ex:
            return "refused: %s" % ex
    with FileLock(sl) as L:
        held_in = held(sl)
        L.say("3 of 9 made")
        said_long = asked(lambda: said(sl))
        L.say("4 of 9")
        said_short = asked(lambda: said(sl))
        try:
            with FileLock(sl, wait=0.5):
                second = "held it too"
        except Held as ex:
            second = "waited" if getattr(ex, "transient", False) is True else "waited, its failure not said to be of the moment"
        except OSError as ex:
            second = "was refused: %s" % ex
    if not held_in:
        fails.append("HELD: a lock file held is held, asked from another handle")
    if (said_long, said_short) != ("3 of 9 made", "4 of 9"):
        fails.append("SAY / SAID: the holder's words are read by anyone, each say replacing the last (said %r then %r)" % (said_long, said_short))
    if second != "waited":
        fails.append("THE FIRST BYTE: another locker opening the file at its end, past the holder's words, waits on the first byte, and past its wait fails as born of the moment (Held, transient) (it %s)" % second)
    if said(sl) is not None or held(sl):
        fails.append("the lock's end clears its words and lets it go (said %r, held %r)" % (said(sl), held(sl)))
    if held(d / "never.lock") or said(d / "never.lock") is not None:
        fails.append("a lock file that is not there is held by nobody and says nothing")
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    import env  # noqa: F401                         # a process started here stands where its starter named it (env.stand_as); a hook importing this module stays where it is
    sys.exit(0 if _selftest() else 1)
