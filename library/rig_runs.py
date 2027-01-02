"""A RIG RUNS WHEN SOMETHING IT READ CHANGED. A rig's pass is a derivation of what the rig read, so it is kept under what it read (A KEPT DERIVATION IS KEYED BY
WHAT IT READ) and read again while all of it still holds; a rig one of whose reads moved runs. One runner for the gate, a builder's proof before a push and
the nightly (app/supervisor.py: gate_runs, which asks here), and one table for the machine: whoever runs a rig first pays, the others read.

WHAT A RIG READ IS SEEN, NEVER LISTED BY HAND: each process the rig starts, and each it starts in turn, writes down from its birth what it reads
(library/recording). The runner turns the record into facts and says each one's value from the checkout as it stands on the disk - a builder's uncommitted edit counts:
  file   the checksum of the file's bytes          is     there as a file, there as a folder, absent
  names  the names in the folder                   asks   the names in the folder that could be the module looked for
  dists  the names of packages in the folder             tool   a program that is no Python, by its place, size and time
  git    what git answered a question about the checkout (GIT_ASKS), asked again        host  whether an address a program asked is this computer's own
What lies outside the checkout is a fact by the same rule, under its whole path. Beside the facts a pass is kept under what ran it (made_by): the command, its
environment, the interpreter and every package it holds, and the runner's own code.

WHAT IS NEVER KEPT, each said with its reason where it ran: a failure; a run one of whose reads was not seen whole (a Python with no record of its birth, a
program that is no Python and was handed the checkout, a start past the one wrapped call, a record that names another recording than this runner's, or none); a run that asked another computer; a run during which something it
read changed (a file saved while the rig ran: which bytes it read is not known); a run after which the rigs' hand state was not empty.

WHAT IT TRUSTS: that the files of the table are what a runner wrote - as the gate trusts its own verdicts, which lie beside them, and no less: whoever can write
there can write those. Not the checkout that made a pass: its key is the bytes, so a builder's checkout and the gate's are one only where they hold the same bytes.
And that whoever writes a file moves its time or its length: bytes replaced by as many, the old time put back by hand, are not seen between two rigs of one list (a
list's first look reads every file).
PYTHON RUNS THE SOURCE THE KEY NAMES: it knows a compiled file by its source's second and length, so a source rewritten as long inside that second would run as it
was before; a compiled file made so near its source that this can be is removed before a rig runs (Runner.run), and Python compiles the bytes that stand.
WHAT A KEY CANNOT HOLD is the moment the rig ran at: a pass says the code is right as of then, and a rig only the clock turns red is found by the nightly, which
runs every rig from nothing once a day, reads no kept pass and keeps none; where a kept pass stood for a rig that is red there, the pass is withdrawn and named.

Run: python library/rig_runs.py (the rig, on a hand checkout with hand rigs)."""
import ast
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio  # noqa: E402
import procs  # noqa: E402
import scratch  # noqa: E402

RECORDER = "sitecustomize.py"                         # the name Python imports by itself at a process's birth
RECORDING = (Path(__file__).resolve().parent / "recording" / RECORDER).read_bytes()   # the recording, as this process loaded it: a runner lays these bytes for its rigs, whatever the file becomes while it runs
WORD = "ORCHARD_RIG_READS"                            # the recording's word to a process (library/recording/sitecustomize.py)
NO_PART = (".rigs", "__pycache__")                    # names that are no part of a checkout's state: the rigs' own hand state, and what Python makes of a source
OWN_STATE = (".git", ".local")                        # a checkout's own state beside its code: its name is seen, what is in it is no fact of the code
LISTED = ("names", "asks", "dists")
ASKED = ("tool", "git", "host")                              # facts of no file of the checkout: each asked afresh, once for a checkout at one moment
PACKAGE = (".dist-info", ".egg-info", ".egg")
GIT_ASKS = ("rev-parse", "ls-files")                  # git's words that only answer, from the checkout and its index: the answer is what was read
PASSES = 20                                           # a rig's kept passes, the newest: the checkouts being worked on at once, each with its own bytes
COMPILING = 60 * fileio.TICK                          # ns: longer than any source takes to compile (the longest here 0.13 s)
CODE = hashlib.sha256(Path(__file__).resolve().read_bytes() + b"\0" + Path(fileio.__file__).read_bytes() + b"\0" + RECORDING).hexdigest()   # the runner's own code, as this process loaded it: this file, the rule a file is read again by (fileio.under_word) and the recording


def recording_name():
    """The name of this runner's recording: what its records say wrote them."""
    return checksum(RECORDING)[:16]


def checksum(data):
    return hashlib.sha256(data).hexdigest()[:32]


def places(environ):
    """The words of an environment that name the temp folder this process was handed (scratch.HANDED): where a run puts what it makes, a place and no input."""
    return {n for n, v in environ.items() if os.path.isabs(v) and os.path.normcase(os.path.realpath(v)) == os.path.normcase(str(scratch.HANDED))}


def machine_env():
    """THE MACHINE'S OWN ENVIRONMENT, as it gives it to a program at a logon: no word of the shell or the session that started this process, so a rig has the
    same environment whoever runs it. Where a run puts its temporary files is this process's own."""
    if os.name != "nt":
        return dict(os.environ)
    import ctypes
    from ctypes import wintypes
    k, a, u = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("userenv", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    u.CreateEnvironmentBlock.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.BOOL]
    u.DestroyEnvironmentBlock.argtypes = [ctypes.c_void_p]
    token, block = wintypes.HANDLE(), ctypes.c_void_p()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 0x8 | 0x2, ctypes.byref(token)):       # TOKEN_QUERY | TOKEN_DUPLICATE
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not u.CreateEnvironmentBlock(ctypes.byref(block), token, False):
            raise ctypes.WinError(ctypes.get_last_error())
        out, at = {}, block.value
        while True:
            line = ctypes.wstring_at(at)
            if not line:
                break
            at += 2 * (len(line) + 1)
            name, _, value = line.partition("=")
            out[name.upper()] = value
        u.DestroyEnvironmentBlock(block)
    finally:
        k.CloseHandle(token)
    out.pop("SESSIONNAME", None)                                     # which screen the person sits at
    return dict({n: v for n, v in out.items() if n}, **{n: os.environ[n] for n in places(os.environ)})


def standing(wt, sums):
    """THE CHECKOUT AS IT STANDS ON THE DISK -> {path from its root: a file's checksum, None for a folder}, the root as ".". Every name is listed and every file
    asked its word at every look; a file is read where its word moved since the look that laid its checksum in `sums` (fileio.under_word). The word is the
    file's own (os.stat), not its folder's: of a file its writer still holds open the folder says what was true before."""
    out = {".": None}
    for at, dirs, files in os.walk(wt):
        rel = os.path.relpath(at, wt).replace("\\", "/")
        pre = "" if rel == "." else rel + "/"
        dirs[:] = [d for d in dirs if d not in NO_PART]
        out.update({pre + d: None for d in dirs})
        dirs[:] = [d for d in dirs if d not in OWN_STATE]
        for f in files:
            p = os.path.join(at, f)
            try:
                st = fileio.stat(p)
                out[pre + f] = fileio.under_word(sums, p, (st.st_mtime_ns, st.st_size), lambda: checksum(fileio.read_bytes(p)))
            except FileNotFoundError:
                pass                                                  # gone since the folder was listed: absent
    return out


def uncompile(wt):
    """The compiled files of a checkout that Python could take for a source they were not made from, removed: each written within COMPILING of its source's moment."""
    for at, dirs, files in os.walk(wt):
        dirs[:] = [d for d in dirs if d not in OWN_STATE + (".rigs",)]
        if os.path.basename(at) != "__pycache__":
            continue
        for f in (f for f in files if f.endswith(".pyc")):
            p = os.path.join(at, f)
            try:
                near = fileio.stat(p).st_mtime_ns - fileio.stat(importlib.util.source_from_cache(p)).st_mtime_ns < COMPILING
            except (FileNotFoundError, ValueError):
                continue                                              # no source of its name, or gone: Python imports nothing from it
            if near:
                with contextlib.suppress(FileNotFoundError):          # another runner's removal came first
                    fileio.remove(p)


class Checkout:
    """What a fact of a rig says now, asked of the checkout as it stood at one moment (standing) and of the machine outside it."""

    def __init__(self, wt, sums):
        self.wt = str(wt)
        self.at = standing(wt, sums)
        self.low = {k.lower(): v for k, v in self.at.items()} if os.name == "nt" else self.at
        self.inside = {}
        for k in self.at:
            if k != ".":
                head, _, tail = k.rpartition("/")
                self.inside.setdefault((head or ".").lower() if os.name == "nt" else (head or "."), []).append(tail)
        self.outside = {}

    def says(self, fact):
        kind, path = fact[0], fact[1]
        if kind in ASKED or os.path.isabs(path):
            if tuple(fact) not in self.outside:
                self.outside[tuple(fact)] = self._outside(*fact)
            return self.outside[tuple(fact)]
        key = path.lower() if os.name == "nt" else path
        if key not in self.low:
            return "absent"
        if kind in LISTED:
            return _names(self.inside.get(key, []), kind, *fact[2:])
        return "folder" if self.low[key] is None else self.low[key] if kind == "file" else "file"

    def _outside(self, kind, path, *more):
        if kind == "host":
            return "own" if path in own_addresses() else "another's"
        if kind == "git":
            got = subprocess.run(unplaced(more[0], self.wt), cwd=os.path.join(self.wt, path), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            return "exit %d %s" % (got.returncode, checksum(placed(got.stdout, self.wt).encode("utf-8")))
        if kind == "tool":
            at = shutil.which(path)
            st = os.stat(at) if at else None
            return "absent" if st is None else "%s %d %d" % (at, st.st_size, st.st_mtime_ns)
        if not os.path.exists(path):
            return "absent"
        if kind in LISTED:
            return _names(os.listdir(path), kind, *more)
        return "folder" if os.path.isdir(path) else checksum(fileio.read_bytes(path)) if kind == "file" else "file"


def _names(names, kind, module=None):
    """What a listing read of a folder's names, as one word: all of them, those that could be the module looked for, or those that name a package."""
    read = {"names": lambda n: True, "asks": lambda n: n == module or n.startswith(module + "."), "dists": lambda n: n.lower().endswith(PACKAGE)}[kind]
    return "\n".join(sorted(filter(read, names)))


def own_addresses():
    """Every address this computer answers at, by the system's own word."""
    return {a[4][0].split("%")[0] for a in socket.getaddrinfo(socket.gethostname(), None)}


def placed(text, wt):
    """Words that name the checkout's own place, without it: a gate's checkout and a builder's stand in two places."""
    for at in (str(wt), str(wt).replace("\\", "/")):
        text = str(text).replace(at, "<the checkout>")
    return text


def unplaced(text, wt):
    return text.replace("<the checkout>", str(wt))


def git_asked(cwd, command, wt):
    """A question git was asked about the checkout, as a fact: (git, the folder it was asked in from the root, the command) - None for any other word of git's, for one
    asked elsewhere than in the checkout, and for anything that is not git."""
    at = re.match(r'''"?git(?:\.exe)?"? (\S+)''', command)
    rel = os.path.relpath(cwd, wt) if at and os.path.normcase(cwd + os.sep).startswith(os.path.normcase(str(wt) + os.sep)) else None
    return ("git", rel.replace("\\", "/"), placed(command, wt)) if rel is not None and at.group(1) in GIT_ASKS else None


def program(app, command):
    """The program a start names: its own argument, else the first word of its command line."""
    command = command.strip()
    return app or (command[1:].split('"', 1)[0] if command.startswith('"') else command.split(" ", 1)[0])


def stood(cwd, command):
    """Where a program was told to work and with what: the folder it was started in and its command - for git, which is told its folder in its first word (-C),
    that folder in place of the one it was started in."""
    at = re.match(r'''"?git(?:\.exe)?"? -C (?:"([^"]+)"|(\S+))(.*)''', command, re.S)
    return "%s %s" % ((os.path.join(cwd, at.group(1) or at.group(2)), at.group(3)) if at else (cwd, command))


def seen(into, wt):
    """WHAT A RUN READ, from its processes' records -> (its facts, why it cannot be kept or None)."""
    lines, tokens, others = set(), set(), set()
    for p in Path(into).iterdir():
        token, _, rest = p.name.partition(".")
        tokens.add(token)
        if rest == "born":                                           # a birth said, no record
            continue
        record = set()
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                record.add(ast.literal_eval(line))
            except (SyntaxError, ValueError):
                record.add(("blind", "a line of a record broke off: %s" % line[:80]))
        lines |= record
        wrote = {ln[1] for ln in record if ln[0] == "by"}
        if wrote != {recording_name()}:
            others.add(", ".join(sorted(wrote)) or "none")
    if "rig" not in tokens:
        return [], "the rig's own process wrote no record of its birth"
    never = {ln[1] for ln in lines if ln[0] == "unstarted"}
    facts, why = {ln for ln in lines if ln[0] in ("file", "is") + LISTED}, [ln[1] for ln in lines if ln[0] == "blind"]
    why += ["a process's record is not this runner's recording's (the one it names: %s): what it left out is not known" % o for o in others]   # a rig that is a runner of its own, its recording another
    own = own_addresses() if any(ln[0] == "host" for ln in lines) else ()
    for name in {ln[1].split("%")[0] for ln in lines if ln[0] == "host"}:
        if name in own:
            facts.add(("host", name))
        else:
            why.append("it asked another computer: %s" % name)
    root = os.path.normcase(str(wt))
    for _, token, cwd, app, command in (ln for ln in lines if ln[0] == "start" and ln[1] not in never):
        name = program(app, command)
        if os.path.basename(name).lower().startswith(("python", "py.exe")):
            if token not in tokens:
                why.append("a Python it started wrote no record of its birth: %s" % command[:160])
        elif git_asked(cwd, command, wt):
            facts.add(git_asked(cwd, command, wt))
        elif root in os.path.normcase(stood(cwd, command)):
            why.append("a program that is no Python was handed the checkout: %s" % command[:160])
        else:
            facts.add(("tool", name))
    own = [f[1] for f in facts if f[1].split("/")[0] in OWN_STATE and "/" in f[1]]
    why += ["it read the checkout's own state: %s" % p for p in own]
    return sorted(facts), "; ".join(sorted(set(why))[:3]) or None


def interpreter(py):
    """THE INTERPRETER AND EVERY PACKAGE IT HOLDS, as one word: its version and place, and each installed package's own list of its files with their checksums
    (RECORD, what the installer wrote: another version or another build is another list)."""
    said = subprocess.run([str(py), "-c", "import sys, sysconfig; print(sys.version.replace(chr(10), ' ')); print(sys.base_prefix); print(sysconfig.get_path('purelib')); print(sysconfig.get_path('platlib'))"],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=120).stdout.splitlines()
    h = hashlib.sha256("\n".join(said).encode("utf-8"))
    for folder in sorted(set(said[2:])):
        for p in sorted(Path(folder).glob("*.dist-info")):
            record = p / "RECORD"
            h.update(("%s\0%s\0" % (p.name, checksum(record.read_bytes()) if record.exists() else "none")).encode("utf-8"))
        for p in sorted(Path(folder).glob("*.pth")):
            h.update(p.name.encode("utf-8") + b"\0" + p.read_bytes())
    return h.hexdigest()[:32]


def environment(wt, kid_env):
    """A rig's environment as one word, the checkout's own place and the temp folder's taken out."""
    temp = places(kid_env)
    words = {k: placed(v, wt) for k, v in kid_env.items() if k not in temp}
    return checksum(json.dumps(words, sort_keys=True).encode("utf-8"))


def made_by(wt, cmd, environment_, python):
    """WHAT RAN A RIG, beside what it read: its command with the checkout's own place taken out (a gate's checkout and a builder's stand in two places), its
    environment (environment), the interpreter (interpreter) and the runner's code."""
    return {"command": [placed(a, wt) for a in cmd], "environment": environment_, "python": python, "runner": CODE}


class Ran:
    """A command run (run): its exit, what it said, and `ended` - the line saying it was ended at its timeout, None for one that ended itself."""

    def __init__(self, returncode, stdout, stderr, ended=None):
        self.returncode, self.stdout, self.stderr, self.ended = returncode, stdout, stderr, ended


def hand_state(wt):
    """THE GATE'S ONE HAND STATE: the folder every rig of a gate stands on, in its order - its data root, the saved work and the computer's home all
    inside it, apart from the worktree's own .local (a child that falls back to the checkout's is seen there)."""
    return Path(wt) / ".rigs"


HAND_MACHINE = "ORCHARD_HAND_MACHINE"                         # the folder a rig's process was given its roots in (hand_machine)


def hand_machine(*words):
    """A RIG THAT RUNS THE APP'S OWN PASSES STANDS ON A MACHINE OF ITS OWN: its first line, before it reads or writes anything. `words` is the rig as it is started
    (its file, from the checkout's root, and its word). A process that was given no such machine starts the rig again in one that is, and ends with its
    verdict: the roots are handed at a process's birth, before any module took its own from paths, so a caller that had imported the app first, or whose
    environment names the machine's data, reaches none of it. Nothing of the starter's environment goes along but the order its work stands in
    (ORCHARD_PRIORITY), and no setting of the machine's or of the checkout's file: no key an ask could carry. In that process the roots paths gives are
    read back and are that machine's, or the rig does not run. -> the machine's folder; it ends with the process that started it."""
    import paths
    import settings
    home = os.environ.get(HAND_MACHINE)
    if home is None:
        home = scratch.folder(prefix="orchard-hand-machine-")
        e = {k: v for k, v in settings.without(machine_env()).items() if not k.startswith("ORCHARD_")}
        e.update({k: os.environ[k] for k in ("ORCHARD_PRIORITY",) if k in os.environ}, **{HAND_MACHINE: home})
        for d in ("local", "state", "computer", "data"):
            e["ORCHARD_" + d.upper()] = os.path.join(home, d)
            os.mkdir(e["ORCHARD_" + d.upper()])
        sys.stdout.flush()
        raise SystemExit(subprocess.run([sys.executable, str(paths.ROOT / words[0]), *words[1:]], cwd=str(paths.ROOT), env=e).returncode)
    home = Path(home).resolve()
    stands = {"local": paths.LOCAL, "state": paths.STATE, "computer": paths.COMPUTER, "data": paths.DATA_HOME}
    astray = {d: str(p) for d, p in stands.items() if p != home / d}
    astray.update({k: v for k, v in os.environ.items() if k.startswith("ORCHARD_") and k not in ("ORCHARD_PRIORITY", HAND_MACHINE, WORD) and k[8:].lower() not in stands})   # a place of its own named beside them
    if astray or not home.is_relative_to(scratch.HOME):
        raise RuntimeError("the rig did not start: it runs on a machine of its own, a folder in %s with each of its roots inside and no other place named. %s says %s; named elsewhere: %s"
                           % (scratch.HOME, HAND_MACHINE, home, astray or "none"))
    settings.ROOT = home
    return home


def left(wt):
    """What the gate's rigs left -> [the files under its hand state and the worktree's own .local, relative, sorted]: none, when each rig kept its
    hand-made things in its own folder."""
    out = []
    for root in (hand_state(wt), Path(wt) / ".local"):
        if root.exists():
            out += sorted("%s/%s" % (root.name, p.relative_to(root).as_posix()) for p in root.rglob("*") if p.is_file())
    return out


def run(cmd, cwd, env, timeout):
    """A rig run to its end or its timeout: (returncode, stdout, stderr); at the timeout the process AND EVERY DESCENDANT are ended
    (procs.kill_tree - the suite starts servers of its own) and the result is exit 124 with the output so far and a line saying so."""
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        out, err = p.communicate(timeout=timeout)
        return Ran(p.returncode, out, err)
    except subprocess.TimeoutExpired:
        procs.kill_tree(procs.of(p.pid))
        try:
            out, err = p.communicate(timeout=30)
        except Exception:
            out, err = "", ""
        ended = "FAIL the rig did not finish within %d s - its process tree was ended" % timeout
        return Ran(124, (out or "") + "\n" + ended + "\n", err or "", ended)


def unrecorded(cmd):
    """`cmd` run to its end where this process stands, under no recording, whoever started this one -> its exit code. Started past the one call a recording
    wraps, which says so (blind): what runs here is part of no pass."""
    word = os.environ.pop(WORD, None)
    try:
        return os.spawnv(os.P_WAIT, cmd[0], [subprocess.list2cmdline([c]) for c in cmd] if os.name == "nt" else list(cmd))   # never spawnve, which ends this Python (3.13 on Windows) with an access violation
    finally:
        if word is not None:
            os.environ[WORD] = word


class Table:
    """THE KEPT PASSES OF THE MACHINE: a folder per rig, a file per pass, written whole under a name made of what it holds - so two runners never write over each other.
    A pass: {rig, by (made_by), facts: [[fact, what it said]], at, secs}."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def of(self, rig):
        """The rig's folder: its command, short enough to read, and the whole command's checksum."""
        return self.folder / ("%s-%s" % ("".join(c if c.isalnum() or c in "._" else "-" for c in rig)[:48], checksum(rig.encode("utf-8"))[:8]))

    def found(self, rig, by, checkout):
        """-> [(its file, the pass)] of the rig that hold: made by the same, every fact saying now what it said then; the newest first."""
        out = []
        for p in self.of(rig).glob("*.json"):
            try:
                kept = fileio.read_json(p)
            except (FileNotFoundError, ValueError):
                continue                                              # taken away by another runner as it was read, or broken: no pass
            if kept["rig"] == rig and kept["by"] == by and all(checkout.says(f) == said for f, said in kept["facts"]):
                out.append((p, kept))
        return sorted(out, key=lambda pk: pk[1]["at"], reverse=True)

    def keep(self, rig, by, facts, at, secs):
        kept = {"rig": rig, "by": by, "facts": facts, "at": at, "secs": secs}
        folder = self.of(rig)
        fileio.write_json(folder / (checksum(json.dumps([by, facts], sort_keys=True).encode("utf-8")) + ".json"), kept)
        for p in sorted(folder.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)[PASSES:]:
            p.unlink(missing_ok=True)


def machine_table(wt):
    """THE MACHINE'S ONE TABLE, found from any checkout of it: in the supervisor's state of the checkout whose worktree `wt` is (the live one, whose gate keeps its
    passes there), whatever state the process asking stands on."""
    got = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=str(wt), capture_output=True, text=True, encoding="utf-8", check=True, timeout=60)
    return Path(got.stdout.strip()).parent / ".local" / "supervisor" / "rigs"


def not_as_laid(wt):
    """The files of a checkout whose line endings are not those git lays on this machine (a new file as an editor wrote it): the gate's checkout holds
    other bytes there, so a pass made on these is not the gate's to read."""
    git = lambda *a: subprocess.run(["git", *a], cwd=str(wt), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout
    if git("config", "--get", "core.autocrlf").strip().lower() != "true":
        return []
    return [ln.split("\t", 1)[1] for ln in git("ls-files", "--eol", "--cached", "--others", "--exclude-standard").splitlines() if "w/lf" in ln.split("\t")[0] and "eol=" not in ln and "-text" not in ln]


class Runner:
    """The rigs of one checkout on one environment, each read from the table or run. No table: every rig runs from nothing and nothing is kept (the nightly)."""

    def __init__(self, wt, kid_env, table=None):
        self.wt, self.env, self.table = Path(wt).resolve(), dict(kid_env), Table(table) if table is not None else None
        self.environment = environment(self.wt, self.env)             # one for every rig of this runner
        self.pythons, self.sums = {}, {}                              # sums: the checksum of each file of the checkout under its word, carried from rig to rig (standing)
        self.recording = Path(scratch.folder(prefix="rig-recording-")) / recording_name()
        self.recording.mkdir()
        (self.recording / RECORDER).write_bytes(RECORDING)

    def by(self, cmd):
        if cmd[0] not in self.pythons:
            self.pythons[cmd[0]] = interpreter(cmd[0])
        return made_by(self.wt, cmd, self.environment, self.pythons[cmd[0]])

    def look(self):
        """The checkout at this moment: what anyone wrote since the last look is seen, and only that is read."""
        return Checkout(self.wt, self.sums)

    def git(self):
        """The checkout's commit and its index: whether what git answers from moved while a rig ran."""
        return [subprocess.run(["git", *a], cwd=str(self.wt), capture_output=True, timeout=60).stdout for a in (("rev-parse", "HEAD"), ("ls-files", "--stage"))]

    def kept(self, rig, cmd):
        """The newest pass of the rig that still holds, or None."""
        held = self.table.found(rig, self.by(cmd), self.look()) if self.table is not None else []
        return held[0][1] if held else None

    def run(self, rig, cmd, cap):
        """The rig run -> (what it said, why its pass is not kept or None)."""
        if self.table is None:
            uncompile(self.wt)
            return run(cmd, str(self.wt), self.env, cap), None
        before, git_before = self.look(), self.git()
        uncompile(self.wt)                                            # after the look: a source written from here on is one that changed while the rig ran
        at, t0 = time.strftime("%Y-%m-%d %H:%M:%S"), time.time()
        with scratch.block("rig-reads-") as into:
            kid = dict(self.env)
            kid.update({WORD: "|".join([str(self.wt), str(into), "rig", str(scratch.HANDED)]), "PYTHONPATH": os.pathsep.join([str(self.recording)] + [p for p in (kid.get("PYTHONPATH"),) if p])})
            ran = run(cmd, str(self.wt), kid, cap)
            secs = round(time.time() - t0, 1)
            if ran.returncode != 0:
                return ran, None
            facts, why = seen(into, self.wt)
        if why is None and ("file", cmd[1].replace("\\", "/")) not in facts:
            why = "the record does not hold the rig's own file"      # a record that misses what is certainly read says nothing of the rest
        if why is None:
            after = self.look()
            said = [[list(f), after.says(f)] for f in facts]
            moved = [f[1] for f, now in said if (os.path.getmtime(f[1]) >= t0 if f[0] == "file" and os.path.isabs(f[1]) and os.path.isfile(f[1])
                                                 else f[0] not in ASKED and not os.path.isabs(f[1]) and before.says(f) != now)]
            moved += ["the checkout's commit or its index"] if any(f[0] == "git" for f in facts) and self.git() != git_before else []
            why = ("it changed while the rig ran: %s" % ", ".join(moved[:5])) if moved else "the rigs' hand state was not empty after it" if left(self.wt) else None
        if why is None:
            self.table.keep(rig, self.by(cmd), said, at, secs)
        return ran, why

    def withdrawn(self, rig, cmd, table):
        """A RIG RED FROM NOTHING WHILE A KEPT PASS OF IT HOLDS: each such pass is taken out of `table` -> when the newest ran, or None when none held."""
        held = table.found(rig, self.by(cmd), self.look())
        for p, _ in held:
            p.unlink(missing_ok=True)
        return held[0][1]["at"] if held else None


def count_said(res):
    """HOW A RUN OF THE LIST IS SAID, one sentence for the gate's log line, the status page and a builder: how many rigs, how many of them ran and how many
    were read from keeping."""
    return "%d rigs: %d ran, %d read from keeping" % (res["rigs"], res["rigs"] - res.get("kept", 0), res.get("kept", 0))


def _selftest():
    """On a hand checkout in this process's own scratch, its rigs small scripts, each run counted where it is started (run)."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)), flush=True)
        if not cond:
            fails.append(name)
    global run, RECORDING
    home = Path(scratch.folder(prefix="rig-runs-")).resolve()
    wt, outside = home / "checkout", home / "outside"
    files = {"lib/shared.py": "WORD = 'one'\n", "lib/other.py": "WORD = 'other'\n", "data/list.txt": "a\nb\n", "data/childs.txt": "the child's\n", "listed/one.txt": "1", "readme.txt": "nobody reads this",
             "reads.py": "import sys; sys.path.insert(0, 'lib'); import shared; print(open('data/list.txt').read(), shared.WORD)\n",
             "apart.py": "import sys; sys.path.insert(0, 'lib'); import other\n",
             "parent.py": "import os, subprocess, sys\nsubprocess.run([sys.executable, '-c', \"open('data/childs.txt').read()\"], env={'SystemRoot': os.environ.get('SystemRoot', '')}, check=True)\n",
             "lister.py": "import os; print(sorted(os.listdir('listed')))\n",
             "asker.py": "import os; print(os.path.exists('data/maybe.txt'))\n",
             "commit.py": "import subprocess; print(subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout)\n",
             "index.py": "import os, subprocess; print(subprocess.run(['git', 'ls-files', '--cached', '.'], cwd=os.getcwd(), capture_output=True, text=True, check=True).stdout)\n",
             "log.py": "import subprocess; subprocess.run(['git', 'log', '-1'], check=True, stdout=subprocess.DEVNULL)\n",
             "red.py": "import sys; print('FAIL'); sys.exit(1)\n",
             "killer.py": "import subprocess, sys\nfor _ in range(5):\n    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n    p.kill()\n    p.wait()\n",
             "deaf.py": "import subprocess, sys\nsubprocess.run([sys.executable, '-I', '-c', \"open('data/list.txt').read()\"], check=True)\n",
             "handed.py": "import subprocess\nsubprocess.run(['cmd', '/c', 'type', 'data\\\\list.txt'] if __import__('os').name == 'nt' else ['cat', 'data/list.txt'], check=True, stdout=subprocess.DEVNULL)\n",
             "abroad.py": "import socket\ntry:\n    socket.getaddrinfo('a-name.invalid', 80)\nexcept OSError:\n    pass\n",
             "itself.py": "import socket\ns = socket.socket(); s.bind(('', 0)); s.listen()\nc = socket.create_connection((socket.gethostbyname(socket.gethostname()), s.getsockname()[1])); c.close()\n",
             "hears.py": "import subprocess, sys\nby = []\nsys.addaudithook(lambda e, a: by.append(sys._getframe(1).f_code.co_filename) if e == '_winapi.CreateProcess' else None)\n"
                         "subprocess.run([sys.executable, '-c', ''], check=True)\nsys.exit(0 if all(b == subprocess.__file__ for b in by) else 1)\n",
             "saved.py": "import pathlib\nold = open('data/list.txt').read()\npathlib.Path('data/list.txt').write_text(old + 'c\\n')\n",
             "runner.py": "import os, sys; sys.path.insert(0, %r); import rig_runs as R\nr = R.Runner('inner', R.machine_env(), 'inner/table')\n"
                          "print([r.run(rig, [sys.executable, rig], 60)[1] for rig in ('killer.py', 'says.py')])\n"
                          "sys.stdout.flush()\nsys.exit(R.unrecorded([sys.executable, 'word.py']))\n" % str(Path(__file__).resolve().parent),
             "word.py": "import os; print('word', os.environ.get(%r))\n" % WORD,
             "stands.py": "import json, os, sys; sys.path.insert(0, %r); import paths, settings, rig_runs as R\nhome = R.hand_machine('stands.py')\n"
                          "print(json.dumps([str(home)] + [str(p) for p in (paths.LOCAL, paths.STATE, paths.COMPUTER, paths.DATA_HOME, paths.KEPT, settings.ROOT)] + [os.environ.get('POLYGON_API_KEY'), os.getcwd()]))\n"
                          "sys.exit(3)\n" % str(Path(__file__).resolve().parent),
             "says.py": "print('said')\n", "inner/says.py": "print('said')\n",
             "leaves.py": "import os, pathlib\np = pathlib.Path(os.environ['ORCHARD_LOCAL']); p.mkdir(parents=True, exist_ok=True); (p / 'left.txt').write_text('x')\n"}
    for name, text in files.items():
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text(text, encoding="utf-8")
    kid_env = dict(machine_env(), ORCHARD_LOCAL=str(hand_state(wt) / "local"))
    table, started, real = home / "table", [], run

    def counted(cmd, *a):
        started.append(cmd[1])
        return real(cmd, *a)

    def ask(*rigs, given=kid_env, at=wt, kept=table):
        """Each rig as the gate asks it -> (the rigs started, {rig: why it was not kept or the exit it had})."""
        runner, said = Runner(at, given, kept), {}
        del started[:]
        for rig in rigs:
            if runner.kept(rig, [sys.executable, rig]) is None:
                ran, why = runner.run(rig, [sys.executable, rig], 120)
                said[rig] = why if ran.returncode == 0 else ran.returncode
        return list(started), said
    good = ("reads.py", "apart.py", "parent.py", "lister.py", "asker.py")
    run = counted
    try:
        first, said = ask(*good)
        again, _ = ask(*good)
        chk("A RIG NOTHING OF WHICH CHANGED IS READ FROM KEEPING AND NOT STARTED: five rigs run once, each pass kept; asked again, no process starts",
            first == list(good) and set(said.values()) == {None} and again == [], (first, said, again))
        (wt / "readme.txt").write_text("changed", encoding="utf-8")
        (wt / "listed" / "one.txt").write_text("a listed file's bytes", encoding="utf-8")
        unread = ask(*good)[0]
        chk("...and a changed file no rig read starts none, a listed file's own bytes among them", unread == [], unread)
        (wt / "lib" / "shared.py").write_text("WORD = 'two'\n", encoding="utf-8")
        module = ask(*good)[0]
        (wt / "data" / "list.txt").write_text("a\nb\nmore\n", encoding="utf-8")
        text = ask(*good)[0]
        chk("A CHANGED FILE RUNS AGAIN EXACTLY THE RIGS THAT READ IT: a module the rig imports, and a file it opens", module == ["reads.py"] and text == ["reads.py"], (module, text))
        (wt / "lib" / "shared.py").write_text("WORD = 'one'\n", encoding="utf-8")
        (wt / "data" / "list.txt").write_text("a\nb\n", encoding="utf-8")
        back = ask(*good)[0]
        chk("...and a file put back as it was is what it was: the pass kept for those bytes is read", back == [], back)
        (wt / "data" / "childs.txt").write_text("changed\n", encoding="utf-8")
        child = ask(*good)[0]
        chk("A FILE ONLY A CHILD PROCESS READ COUNTS, the child given an environment with nothing of its starter's in it", child == ["parent.py"], child)
        (wt / "listed" / "two.txt").write_text("2", encoding="utf-8")
        listed = ask(*good)[0]
        (wt / "data" / "maybe.txt").write_text("", encoding="utf-8")
        maybe = ask(*good)[0]
        (wt / "lib" / "json").mkdir()
        (wt / "lib" / "json" / "__init__.py").write_text("", encoding="utf-8")
        (wt / "lib" / "unasked.py").write_text("", encoding="utf-8")
        shadow = ask(*good)[0]
        chk("A NEW NAME IN A LISTED FOLDER RUNS THE RIG THAT LISTED IT, a name asked for and absent the rig that asked; a new file beside a module a rig imports is none of what it read",
            listed == ["lister.py"] and maybe == ["asker.py"] and shadow == [], (listed, maybe, shadow))
        (wt / "lib" / "other").mkdir()
        (wt / "lib" / "other" / "__init__.py").write_text("WORD = 'shadow'\n", encoding="utf-8")
        over = ask(*good)[0]
        chk("...and a new name that could be the module it imports runs it", over == ["apart.py"], over)
        runner, read_, asked_for = Runner(wt, kid_env, table), fileio.read_bytes, []
        bytes_, p = wt / "data" / "list.txt", [sys.executable, "reads.py"]
        then = time.time_ns() - 60 * fileio.TICK
        for f in (q for q in wt.rglob("*") if q.is_file()):
            os.utime(f, ns=(then, then))                              # as a checkout stands that was laid a minute ago
        fileio.read_bytes = lambda q: (asked_for.append(Path(q).name), read_(q))[1]

        def looked():
            del asked_for[:]
            return runner.look().at, sorted(asked_for)
        try:
            first, all_ = looked()
            still = looked()
            bytes_.write_bytes(bytes_.read_bytes().replace(b"a", b"z"))         # as many bytes, by anyone
            after_ = looked()
            chk("A LOOK READS WHAT MOVED: the first every file, the next none, and after one file is rewritten with as many bytes that file alone, its new bytes said",
                len(all_) == sum(v is not None for v in first.values()) and still == (first, []) and after_[1] == ["list.txt"] and after_[0] == dict(first, **{"data/list.txt": checksum(read_(bytes_))}),
                (len(all_), still[1], after_[1]))
            word = bytes_.stat().st_mtime_ns
            bytes_.write_bytes(bytes_.read_bytes().replace(b"z", b"y"))
            os.utime(bytes_, ns=(word, word))                         # the second write inside the first one's tick of the disk's clock: one word, two contents
            tick = looked()
            chk("A FILE WRITTEN TWICE INSIDE ONE TICK OF THE DISK'S CLOCK IS SEEN: the same length and the same moment, other bytes", tick[0]["data/list.txt"] == checksum(read_(bytes_)) != after_[0]["data/list.txt"], tick[1])
            os.utime(bytes_, ns=(then + fileio.TICK, then + fileio.TICK))
            looked()
            with open(bytes_, "r+b") as held_:
                held_.write(b"x")
                held_.flush()
                open_ = looked()[0]["data/list.txt"]
            chk("A FILE ITS WRITER STILL HOLDS OPEN IS SEEN AS IT IS, not as it was before", open_ == checksum(read_(bytes_)), open_)
        finally:
            fileio.read_bytes = read_
        os.utime(bytes_, ns=(then + 2 * fileio.TICK, then + 2 * fileio.TICK))
        between = []
        for new in (None, b"q", b"r"):                               # one runner, as the gate's list has one: nothing written between two rigs, then a write between, then another inside its tick
            if new:
                was_ = bytes_.stat().st_mtime_ns
                bytes_.write_bytes(new + bytes_.read_bytes()[1:])
                if new == b"r":
                    os.utime(bytes_, ns=(was_, was_))
            had = runner.kept("reads.py", p) is not None
            between.append((had, None if had else runner.run("reads.py", p, 120)[1], runner.kept("reads.py", p) is not None))
        chk("A FILE WRITTEN BETWEEN TWO RIGS OF ONE LIST RUNS ITS READER, with as many bytes, and again inside the same tick; the pass kept is that of the new bytes", between == [(False, None, True)] * 3, between)
        bytes_.write_text("a\nb\n", encoding="utf-8")
        module_ = wt / "lib" / "compiled.py"
        module_.write_text("WORD = 'one'\n", encoding="utf-8")
        os.utime(module_, ns=(then, then))                            # long since written: what Python compiles of it now stands
        (wt / "compiled_rig.py").write_text("import sys; sys.path.insert(0, 'lib'); import compiled; sys.exit(0 if compiled.WORD == 'one' else 1)\n", encoding="utf-8")
        ask("compiled_rig.py")
        made = next((wt / "lib" / "__pycache__").glob("compiled.*.pyc"))
        when = made.stat().st_mtime_ns
        shutil.rmtree(Table(table).of("compiled_rig.py"))             # the pass of the run that compiled it, which opened the source: the next is of one that read the compiled file alone
        fresh = [ask("compiled_rig.py") for _ in range(2)]
        untouched = made.stat().st_mtime_ns == when
        module_.write_text("WORD = 'other'\n", encoding="utf-8")
        chk("A COMPILED MODULE IS ITS SOURCE: a rig that read a module from its compiled file alone is kept, and runs when the source changes",
            fresh == [(["compiled_rig.py"], {"compiled_rig.py": None}), ([], {})] and untouched and ask("compiled_rig.py") == (["compiled_rig.py"], {"compiled_rig.py": 1}), (fresh, untouched))
        second = time.time_ns() // fileio.TICK * fileio.TICK
        stale = []
        for kept_in in (table, None):
            for word, at_ in (("one", second), ("two", second + fileio.TICK // 2)):      # as long, inside the same second: to Python the compiled file is still this source's
                module_.write_text("WORD = '%s'\n" % word, encoding="utf-8")
                os.utime(module_, ns=(at_, at_))
                stale.append(Runner(wt, kid_env, kept_in).run("compiled_rig.py", [sys.executable, "compiled_rig.py"], 120)[0].returncode)
        chk("PYTHON RUNS THE SOURCE THAT STANDS: a module rewritten as long inside the second its compiled file names runs as rewritten, in a gate and in a nightly", stale == [0, 1, 0, 1], stale)
        red = [ask("red.py")[1] for _ in range(2)]
        chk("A FAILURE IS NOT KEPT: a red rig runs every time it is asked", red == [{"red.py": 1}] * 2 and not list(Table(table).of("red.py").glob("*.json")), red)
        never = ("deaf.py", "handed.py", "abroad.py", "saved.py", "leaves.py")
        why = ask(*never)[1]
        shutil.rmtree(hand_state(wt), ignore_errors=True)
        twice = ask(*never)[0]
        shutil.rmtree(hand_state(wt), ignore_errors=True)
        chk("A RIG WHOSE READS WERE NOT SEEN WHOLE IS NOT KEPT, and says why: a Python that hears no word of its starter, a program that is no Python handed the checkout, another computer asked, "
            "a file it read changed while it ran, a file left in the hand state", twice == list(never) and "no record of its birth" in str(why["deaf.py"]) and "handed the checkout" in str(why["handed.py"])
            and "another computer: a-name.invalid" in str(why["abroad.py"]) and "data/list.txt" in str(why["saved.py"]) and "not empty" in str(why["leaves.py"]), (twice, why))
        at = str(wt)
        chk("THE RECORDING IS NOT SEEN BY WHAT IT RECORDS: a rig whose own hook reads who starts a process finds the file that asked, as it would unrecorded", ask("hears.py") == (["hears.py"], {"hears.py": None}))
        (wt / "inner" / "killer.py").write_text(files["killer.py"], encoding="utf-8")
        true_, over = RECORDING, {}
        try:
            for name, bytes_ in (("the same", true_), ("another", true_.replace(b"                birth(token, made[0])", b"                pass"))):   # the other gives the handle before the birth is said
                RECORDING = bytes_
                with_ = Runner(wt, kid_env, table)
                ran_, why_ = with_.run("runner.py", [sys.executable, "runner.py"], 120)
                over[name] = (ran_.returncode, ran_.stdout.split("\n")[:2], "not this runner's recording's (the one it names: %s)" % checksum(true_)[:16] in (why_ or ""), "os.spawn" in (why_ or "") or "_winapi" in (why_ or ""), ran_.stderr[-300:])
        finally:
            RECORDING = true_
        chk("A RUNNER UNDER ANOTHER RUNNER RECORDS BY ITS OWN RECORDING, whatever the one above it lays: its rigs are seen and kept; the one above knows a record of another version and keeps nothing; "
            "and what runs unrecorded has no word of a recording, and is said to be unseen", over == {"the same": (0, ["[None, None]", "word None"], False, True, ""), "another": (0, ["[None, None]", "word None"], True, True, "")}, over)
        good_, said_ = b"('by', '%s')\n" % recording_name().encode(), {}
        for name, bytes_ in (("this runner's", good_), ("another's", b"('by', 'another')\n"), ("nobody's", b""), ("both", good_ + b"('by', 'another')\n")):   # the rig's own record is good in each: one process's alone is not
            into = Path(scratch.folder(prefix="records-"))
            for f, text in (("rig.1.1", good_ + b"('file', 'reads.py')\n"), ("rig.born", b""), ("1-1.2.2", bytes_ + b"('file', 'data/list.txt')\n"), ("1-1.born", b"")):
                (into / f).write_bytes(text)
            said_[name] = seen(into, wt)[1]
        mark = "a process's record is not this runner's recording's (the one it names: %s)"
        chk("A RECORD IS READ WHEN IT NAMES THIS RUNNER'S RECORDING, and nothing else is: one that names another, both or none is not known, and the reason says what it named",
            said_["this runner's"] is None and [mark % w in str(said_[k]) for k, w in (("another's", "another"), ("nobody's", "none"), ("both", ", ".join(sorted((recording_name(), "another")))))] == [True] * 3, said_)
        try:
            RECORDING = true_.replace(b'        r.say("by", os.path.basename(here))', b"        pass")
            mute = Runner(wt, kid_env, home / "mute").run("says.py", [sys.executable, "says.py"], 120)[1]
            differs = RECORDING != true_
        finally:
            RECORDING = true_
        chk("...so a rig whose recording says no name is not kept, run for real", differs and mark % "none" in str(mute) and not list(Table(home / "mute").of("says.py").glob("*.json")), mute)
        killed = [ask("killer.py") for _ in range(2)]
        chk("A PYTHON ENDED THE MOMENT IT WAS STARTED IS SEEN: its starter has its handle once its birth is written down, so the rig is kept", killed == [(["killer.py"], {"killer.py": None}), ([], {})], killed)
        named = {"ORCHARD_" + d.upper(): str(home / "the machine's" / d) for d in ("local", "state", "computer", "data", "kept", "books")}
        called = "import sys; sys.path.insert(0, %r); import paths, rig_runs as R; paths.ROOT = R.Path(%r); R.hand_machine('stands.py'); print('went on')" % (str(Path(__file__).resolve().parent), str(wt))
        stood_ = [subprocess.run([sys.executable] + cmd_, cwd=str(wt), capture_output=True, text=True, timeout=120, env=dict(machine_env(), POLYGON_API_KEY="a-key", **named, **more))
                  for cmd_, more in ((["-c", called], {}), (["stands.py"], {HAND_MACHINE: str(home / "the machine's")}))]
        given = json.loads(stood_[0].stdout) if stood_[0].stdout.startswith("[") else []
        chk("A RIG STANDS ON A MACHINE OF ITS OWN, WHOEVER STARTS IT: called by a process that had read the machine's roots and holds a key, its own process is given a root of each kind inside one new folder, no key and no "
            "setting's file, and its verdict ends the caller; a folder that is no such machine is refused, and nothing is written where the starter pointed",
            stood_[0].returncode == 3 and len(given) == 9 and "went on" not in stood_[0].stdout and Path(given[0]).is_relative_to(scratch.HOME) and all(Path(p).is_relative_to(given[0]) for p in given[:7])
            and given[7] is None and Path(given[8]) == wt and stood_[1].returncode == 1 and not stood_[1].stdout and "the rig did not start" in stood_[1].stderr and not (home / "the machine's").exists(),
            [(s_.returncode, s_.stdout[-600:], s_.stderr[-400:]) for s_ in stood_])
        itself = [ask("itself.py") for _ in range(2)]
        chk("THIS COMPUTER'S OWN ADDRESS IS NO OTHER COMPUTER: a rig that asks itself at it is kept, under the address being this computer's", itself == [(["itself.py"], {"itself.py": None}), ([], {})], itself)
        chk("GIT WORKS WHERE IT IS TOLD: a folder outside the checkout though it was started inside, the checkout when it is told that or nothing",
            at not in stood(at, 'git -C %s init -q' % outside) and at not in stood(at, 'git -C "%s" status' % outside) and at in stood(at, "git ls-files") and at in stood(str(home / "x"), "git -C %s log" % at)
            and at in stood(at, "git -C %s diff --no-index a %s" % (outside, at)) and at in stood(at, "git -C lib status"))
        cmd = [sys.executable, "apart.py"]

        def held(given=kid_env, cmd=cmd, python=None, runner=None):
            global CODE
            asks, code = Runner(wt, given, table), CODE
            asks.pythons.update({cmd[0]: python} if python else {})
            CODE = runner or code
            try:
                return asks.kept("apart.py", cmd) is not None
            finally:
                CODE = code
        by = {"the same": held(), "packages": held(python="another"), "runner": held(runner="another"), "command": held(cmd=cmd + ["--word"]), "environment": held(given=dict(kid_env, A_WORD="1")),
              "temp folder": held(given=dict(kid_env, ANOTHER=str(scratch.HANDED)))}
        chk("A PASS MADE BY ANOTHER IS NOT USED: another set of packages, another runner's code, another command or environment, each alone; the same is, wherever its temp folder is named",
            by == {"the same": True, "packages": False, "runner": False, "command": False, "environment": False, "temp folder": True}, by)
        g = lambda *a, at=wt: subprocess.run(["git", "-c", "user.name=rig", "-c", "user.email=rig@example.com", "-c", "core.autocrlf=false", *a], cwd=str(at), capture_output=True, text=True, check=True)
        g("init", "-q")
        g("add", "readme.txt")
        g("commit", "-qm", "one")
        asks = ("commit.py", "index.py")
        first, said = ask(*asks)
        again = ask(*asks)[0]
        g("add", "reads.py")
        index = ask(*asks)[0]
        g("commit", "-qm", "two")
        commit = ask(*asks)[0]
        chk("WHAT GIT ANSWERED IS WHAT WAS READ: a rig that asks the commit runs again at another commit, one that asks the index's names when a name is added, each alone; another word of git's is not seen whole",
            first == list(asks) and set(said.values()) == {None} and again == [] and index == ["index.py"] and commit == ["commit.py"] and "handed the checkout" in str(ask("log.py")[1]), (first, said, again, index, commit))
        (wt / ".local").mkdir(exist_ok=True)
        (wt / ".local" / "live.txt").write_text("the checkout's own", encoding="utf-8")
        for name, path in (("own_local.py", ".local/live.txt"), ("own_git.py", ".git/HEAD")):
            (wt / name).write_text("open(%r).read()\n" % path, encoding="utf-8")
        own = [ask("own_local.py", "own_git.py") for _ in range(2)]
        shutil.rmtree(wt / ".local")
        chk("A RIG THAT READS THE CHECKOUT'S OWN STATE IS NOT KEPT, and says so: a file under its .local, and one under its .git",
            own == [(["own_local.py", "own_git.py"], {"own_local.py": "it read the checkout's own state: .local/live.txt", "own_git.py": "it read the checkout's own state: .git/HEAD"})] * 2, own)
        site = home / "venv"
        said_of = {"purelib": str(site), "platlib": str(site)}
        asked_ = subprocess.run
        (site / "a-1.0.dist-info").mkdir(parents=True)
        (site / "a-1.0.dist-info" / "RECORD").write_text("a.py,sha256=1,1", encoding="utf-8")
        words = lambda *a, **k: type("Said", (), {"stdout": "3\nbase\n%s\n%s\n" % (said_of["purelib"], said_of["platlib"])})
        subprocess.run = words
        try:
            one = interpreter("py")
            same = interpreter("py")
            (site / "a-1.0.dist-info" / "RECORD").write_text("a.py,sha256=2,1", encoding="utf-8")
            built = interpreter("py")
            (site / "b-2.0.dist-info").mkdir()
            more = interpreter("py")
        finally:
            subprocess.run = asked_
        chk("THE PACKAGES' IDENTITY MOVES WITH A PACKAGE: another build of one, and one more, each another word; nothing changed, the same", one == same and len({one, built, more}) == 3, (one, same, built, more))
        ask(*good)                                                    # the pass of the bytes as they stand now
        shutil.copytree(wt, outside)
        moved = ask(*good, at=outside, given=dict(machine_env(), ORCHARD_LOCAL=str(hand_state(outside) / "local")))[0]
        chk("WHOEVER RUNS FIRST PAYS, THE OTHERS READ: another checkout of the same bytes, at another place, starts none", moved == [], moved)
        files_before = sorted(str(p) for p in table.rglob("*"))
        nightly = [ask("apart.py", kept=None)[0] for _ in range(2)]
        chk("WITH NO TABLE (the nightly) A RIG RUNS FROM NOTHING AND NOTHING IS KEPT, though a pass of it holds", nightly == [["apart.py"]] * 2 and sorted(str(p) for p in table.rglob("*")) == files_before, nightly)
        gone = Runner(wt, kid_env).withdrawn("apart.py", [sys.executable, "apart.py"], Table(table))
        chk("A KEPT PASS OF A RIG RED FROM NOTHING IS WITHDRAWN, and when it ran is said: the next ask runs it; a rig with none says none",
            gone and ask("apart.py")[0] == ["apart.py"] and Runner(wt, kid_env).withdrawn("red.py", [sys.executable, "red.py"], Table(table)) is None, gone)
        for k in range(PASSES + 3):
            Table(table).keep("many", {"n": k}, [], "", 0)
        chk("A RIG'S PASSES ARE THE NEWEST %d" % PASSES, len(list(Table(table).of("many").glob("*.json"))) == PASSES)
    finally:
        run = real
    os.environ["A_SHELLS_WORD"] = "said by the shell"
    try:
        mine = machine_env()
    finally:
        del os.environ["A_SHELLS_WORD"]
    chk("A RIG'S ENVIRONMENT IS THE MACHINE'S, no word of the shell that started the runner in it", os.name != "nt" or ("A_SHELLS_WORD" not in mine and mine.get("PATH") and mine.get("SYSTEMROOT")), sorted(mine))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if WORD in os.environ:                                          # THE RIG OF THE RECORDING STANDS UNDER NO OTHER: the gate that runs it is the runner that answers now, this code may be the next
        sys.exit(unrecorded([sys.executable, str(Path(__file__).resolve())]))
    sys.exit(0 if _selftest() else 1)
