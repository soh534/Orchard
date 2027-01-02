"""WHAT A PROCESS READS, WRITTEN DOWN FROM ITS BIRTH (library/rig_runs.py puts this folder first on a rig's import path, and Python imports a module
of this name by itself before any code of the program): so the script itself, every module, and a child that runs one line and imports nothing of
Orchard's are all seen - a hook that waited for an import of the program's own would miss what was read before it.

  file   a file opened to read, or whose state was asked (os.stat: its size and its time say something of its content)
  is     a name asked only whether it is there, and as what
  names  a folder listed
  dists  a folder of the import path listed for the installed packages it says: the names of packages, never the whole folder
  asks   a module looked for in a folder of the import path: what it read there is the names that could be that module, never the whole folder
  start  a program started: its token, the folder it stood in, its command; `unstarted` when the system refused the start
  host   another computer asked
  blind  a read this record cannot see: the run is never kept
  by     which recording wrote this: the name of the folder its runner laid it in

EVERY START CARRIES THE RECORDING ON, whatever environment the program gave its child: the system's one call that starts a program is wrapped, and the
child is handed its token there. A Python writes the token's record at its birth; a start of a Python with no record was not seen (rig_runs.seen). THE START OF A PYTHON
ENDS WITH ITS BIRTH SAID: the program that started it has its handle once the record stands, or once it ended by itself, so none is ended by its starter before it could speak.
A PROCESS HAS ONE RECORDING, THE NEAREST RUNNER'S: a rig that is a runner itself lays its own for the rigs it starts, and that one speaks there, to every runner above it too.
Each line is written the moment the thing is first read, so a process ended from outside has said all it read until then.
The word it is handed (ORCHARD_RIG_READS) is a list, root|folder|token|temp folder after one another: a rig that runs a runner of its own is recorded by both."""
import os
import sys

WORD = "ORCHARD_RIG_READS"


def heard(word):
    """The word -> [(root, folder, token, temp folder)]."""
    w = (word or "").split("|")
    return [tuple(w[k:k + 4]) for k in range(0, len(w) - 3, 4)]


class _Record:
    """One runner's record of this process: what lies under its root by its path from there, what lies outside whole; the temp folder the rigs were handed,
    the interpreter and the system are no reads of it (the interpreter and its packages are in a pass's key by name)."""

    def __init__(self, root, into, token, scratch):
        self.root, self.into, self.token, self.scratch = root, into, token, scratch
        self.under = os.path.normcase(root).rstrip("\\/") + os.sep
        own = [os.path.join(root, ".rigs"), sys.prefix, sys.base_prefix, os.environ.get("SystemRoot") or os.sep + "proc", os.path.dirname(os.path.abspath(__file__)), into, scratch]
        own = {os.path.normcase(at(p)).rstrip("\\/") + os.sep for p in own for at in (os.path.realpath, os.path.abspath)}
        self.own = tuple(p for p in own if not self.under.startswith(p))   # a folder the checkout itself stands in (a hand checkout in a temp folder) hides none of it
        self.seen = set()
        self.fd = os.open(os.path.join(into, "%s.%d.%d" % (token, os.getpid(), id(self))), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0))

    def say(self, *line):
        if line not in self.seen:
            self.seen.add(line)
            os.write(self.fd, (repr(line) + "\n").encode("utf-8", "backslashreplace"))

    def path(self, kind, full, *more):
        low = os.path.normcase(full)
        if low + os.sep == self.under:
            self.say(kind, ".", *more)
        elif (low + os.sep).startswith(self.own):
            return
        elif low.startswith(self.under):
            self.say(kind, full[len(self.under):].replace("\\", "/"), *more)
        elif full[1:2] == ":" or os.sep == "/":                   # a device or a pipe (\\.\nul) is no file
            self.say(kind, full.replace("\\", "/"), *more)


def _stand():
    stat = os.stat                                            # the system's own, before it is recorded (asked)
    records = [_Record(*r) for r in heard(os.environ.get(WORD))]
    if not records:
        return
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p)) != os.path.normcase(here)]   # its own folder is on the path only to be found at the birth

    for r in records:
        r.say("by", os.path.basename(here))
    for r in records:
        os.close(os.open(os.path.join(r.into, r.token + ".born"), os.O_WRONLY | os.O_CREAT))     # said once every record of this process stands and names its recording: its starter may end it from here

    def note(kind, path, *more):
        """A path read, said to every record; a path given as a number is a file already opened."""
        if isinstance(path, int):
            return
        full = os.path.abspath(os.fsdecode(path if path is not None else "."))
        full = full[4:] if full.startswith("\\\\?\\") else full
        head, tail = os.path.split(full)
        if kind == "file" and os.path.basename(head) == "__pycache__":      # A COMPILED MODULE IS ITS SOURCE: read in its place, so what was read is the source
            kind, full = "file", os.path.join(os.path.dirname(head), tail.split(".", 1)[0] + ".py")
        elif "__pycache__" in full:
            return
        for r in records:
            r.path(kind, full, *more)

    def everywhere(*line):
        for r in records:
            r.say(*line)

    def of_handle(handle):
        """The file a system handle stands for, opened by a call of the system's own (fileio.open_held): None for a pipe or a console."""
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.GetFileType.argtypes = [ctypes.c_void_p]
        k.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong]
        if k.GetFileType(handle) != 1:
            return None
        buf = ctypes.create_unicode_buffer(32768)
        return buf.value if k.GetFinalPathNameByHandleW(handle, buf, len(buf), 0) else ""

    DISTS = os.path.normcase(os.path.join(os.path.dirname(os.__file__), "importlib", "metadata"))
    LOCAL = ("127.0.0.1", "::1", "localhost", "0.0.0.0", "", None, (os.environ.get("COMPUTERNAME") or "localhost").lower())   # this computer, its own name too

    def host(address):
        name = address[0] if isinstance(address, tuple) else address
        name = name.decode("ascii", "replace") if isinstance(name, bytes) else name
        if (name.lower() if isinstance(name, str) else name) not in LOCAL:
            everywhere("host", str(name))

    def hook(event, args):
        try:
            if event == "open":
                path, mode, flags = args
                writes = (not set(mode) & set("r+")) if isinstance(mode, str) else bool((flags or 0) & os.O_WRONLY)
                if path is not None and not writes:
                    note("file", path)
            elif event in ("os.listdir", "os.scandir"):
                by = sys._getframe(1).f_code.co_filename
                if not by.startswith("<frozen importlib"):                # the import system's own listing: what it read of it is said by the finder below
                    note("dists" if os.path.normcase(by).startswith(DISTS) else "names", args[0])
            elif event in ("sqlite3.connect", "shutil.copyfile", "_winapi.CopyFile2", "cpython.run_file"):
                note("file", args[0])
            elif event == "msvcrt.open_osfhandle":
                path = of_handle(args[0])
                if path == "":
                    everywhere("blind", "a file opened by a system handle with no name")
                elif path is not None:
                    note("file", path)
            elif event in ("socket.connect", "socket.sendto"):
                host(args[1])
            elif event == "socket.getaddrinfo":
                host(args[0])
            elif event in ("os.system", "os.startfile", "os.startfile/2", "os.exec", "os.spawn", "os.posix_spawn", "os.fork"):
                everywhere("blind", "a program started by %s: %s" % (event, str(args[0])[:120]))
        except Exception as e:                                            # a hook that raised would stop the read itself
            everywhere("blind", "the record of %s failed: %s: %s" % (event, type(e).__name__, e))

    class Finder:
        """First on the import system's list, finds nothing itself: says which module was looked for in which folder of the checkout."""

        @staticmethod
        def find_spec(name, path=None, target=None):
            for d in list(path if path is not None else sys.path):
                if isinstance(d, str):
                    note("asks", d or ".", name.rpartition(".")[2])
            return None

    def asked(owner, name, kind):
        was = getattr(owner, name)

        def ask(path, *a, **k):
            try:
                note(kind, path)
            except (TypeError, ValueError):
                pass                                                      # not a path: the call itself says so
            return was(path, *a, **k)
        ask.__name__, ask.__doc__ = name, was.__doc__
        for held in (os.supports_follow_symlinks, os.supports_dir_fd, os.supports_fd):
            if was in held:
                held.add(ask)
        setattr(owner, name, ask)

    for name, kind in (("stat", "file"), ("lstat", "is"), ("access", "is")):
        asked(os, name, kind)
    for name in ("exists", "isfile", "isdir", "lexists", "islink", "isjunction"):
        asked(os.path, name, "is")

    if os.name == "nt":
        import _winapi
        create, count = _winapi.CreateProcess, [0]
        SUSPENDED, DEAF_MS, LOOK_MS = 0x4, 10_000, 2                # a Python told to hear no word of its starter (-I, -E, -S) says nothing: waited for this long, and not seen

        def is_python(app, command):
            word = str(app or "") or str(command or "").strip()
            word = word if app else word[1:].split('"', 1)[0] if word.startswith('"') else word.split(" ", 1)[0]
            return os.path.basename(word).lower().startswith(("python", "py.exe"))

        def birth(token, process):
            """Until the Python just started says its birth, or has ended."""
            for _ in range(DEAF_MS // LOOK_MS):
                try:
                    stat(os.path.join(records[0].into, token + ".born"))
                    return
                except OSError:
                    if _winapi.WaitForSingleObject(process, LOOK_MS) == _winapi.WAIT_OBJECT_0:
                        return

        def asks(*a):
            return create(*a)

        def start(app, command, pa, ta, inherit, flags, given, cwd, info):
            count[0] += 1
            token = "%d-%d" % (os.getpid(), count[0])
            kid = dict(os.environ if given is None else given)
            mine = {r.into for r in records}
            words = [w for r in records for w in (r.root, r.into, token, r.scratch)] + [w for h in heard(kid.get(WORD)) if h[1] not in mine for w in h]
            kid[WORD] = "|".join(words)
            if len(words) == 4 * len(records):                          # no nearer runner named itself to this child: this recording is its own
                at = next((k for k in kid if k.upper() == "PYTHONPATH"), "PYTHONPATH")
                others = [p for p in (kid.get(at) or "").split(os.pathsep) if p and p != here]
                kid[at] = os.pathsep.join([here] + others)
            everywhere("start", token, os.path.abspath(str(cwd) if cwd else "."), str(app or ""), str(command or ""))
            try:
                go = type(start)(asks.__code__.replace(co_filename=sys._getframe(1).f_code.co_filename), {}, "asks", None, asks.__closure__)   # asked from a frame that says its caller's file: a hook of the program's own reads who starts a process there, and the recording is no one
                made = go(app, command, pa, ta, inherit, flags, kid, cwd, info)
            except BaseException:
                everywhere("unstarted", token)
                raise
            if is_python(app, command) and not flags & SUSPENDED:
                birth(token, made[0])
            return made
        _winapi.CreateProcess = start
    else:
        everywhere("blind", "what a process starts is recorded on Windows alone")
    sys.meta_path.insert(0, Finder)
    sys.addaudithook(hook)


_stand()
