# -*- coding: utf-8 -*-
"""THE COPY OF WHAT CANNOT BE MADE AGAIN (2026-11-05: the work safe, 3-2-1 with a tested restore).

  WHAT IS KEPT is what neither the code nor the vendor can give back (SET, each with its reason); everything else on the machine is made again from these. A file is kept because it is named here, so a
  key, a login or a heavy store cannot arrive by being beside one.
  THE STORE is git: a bare repository on the other physical disk (DEST), each change one commit. Git is on the machine and is the standard tool for this: a commit never overwrites an older one, every byte is
  named by its hash (git fsck says whether they still are), and a history goes elsewhere by a push. `latest` beside it is the last copy as plain files.
  A PASS copies what changed, by size and time, and commits; nothing changed, no commit. A file moving while it is read waits for the next pass. It reads no heavy data and runs at low priority.
  A FOLDER OF STATEMENTS IS ONE TAR in the copy (statements/<name>.tar, its bytes a function of its files' names and bytes alone): 25,000 small files cost that disk minutes to write and to list, one at a time (measured 2026-11-05: over 570 s and not done), and git deltas a tar well.
  THE DRILL (restore, drill): a commit restored into a scratch folder, every file against its hash, and the app's own readers and one strategy's run on the restored files against the same on the machine's. A copy
  never restored is a hope. The loop runs one a day.
  THE OFF-MACHINE COPY is one setting: "remote" in SETTINGS, the url to push to after each commit. None: nothing leaves the machine.
  ITS WORD is STATUS: failing() is the alert's sentence, None while copies stand and are fresh.

  python backup.py --selftest    the rig, by hand folders
  python backup.py --once        one pass now      --drill   one drill now      --loop   the machine's child: a pass as work changes, a drill a day      --status"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import paths

DEST = Path(os.environ.get("ORCHARD_BACKUP") or (Path.home() / "OrchardBackup"))   # the other physical disk than the checkout's and the store's
STATUS = paths.LOCAL / "supervisor" / "backup.json"     # what the last pass and drill said: read by the alert and the status page
SETTINGS = paths.LOCAL / "supervisor" / "backup_settings.json"
WORK_EVERY_S = 60                                       # how often the work is looked at: a stat of a few hundred files
STATEMENTS_EVERY_S = 3600                               # the vendor's statements change with a refresh and are 25,000 files to look at
DRILL_EVERY_S = 86400
STALE_S = 3 * STATEMENTS_EVERY_S                        # no pass this long while the loop should run: said as failing


def _not_heartbeat(p):
    return p.name not in ("round.json", "session.json") and p.suffix != ".log"   # rewritten every round: a heartbeat, never work


def _not_lock(p):
    return p.suffix != ".lock"


def _a_script(p):
    return p.suffix in (".py", ".md", ".txt") and p.stat().st_size < 2_000_000   # a study's code and words; its results come back by running it


def default_set():
    """[(its folder in the copy, the folder on the machine or a file, which of its files, how often, why it cannot be made again)]."""
    return [("library_data", paths.DATA, _not_lock, "work", "the saved strategies, mixes and lines, and the curated facts, as they stand (several untracked in git)"),
            ("books", paths.BOOKS, None, "work", "the books' definitions, one untracked in git"),
            ("state", paths.STATE / "state", _not_heartbeat, "work", "the books' ledgers and the account's: fills that happened once"),
            ("researcher", paths.ROOT / "prototyping" / "researcher", None, "work", "the research agent's written results, untracked"),
            ("lab", paths.ROOT / "lab", None, "work", "a person's own workspace"),
            ("studies", paths.LOCAL / "studies", _a_script, "work", "the studies' code and words, outside git"),
            ("conversation", paths.LOCAL / "investing_conversation.txt", None, "work", "the exported conversation"),
            ("memory", Path.home() / ".claude" / "projects" / "E--Code-Orchard" / "memory", None, "work", "the sessions' memory of decisions"),
            ("index_list", paths.INDEX_LIST, None, "statements", "the S&P list as the public tables said it, each reply under its revision: a table never says its past again"),
            ("ingest", paths.INGEST, None, "statements", "the split feed and its check as they came"),
            ("reference", paths.REF, None, "statements", "what the vendor said of each name, each statement with its moment: the vendor answers only for today")]


def _files(entries, kinds):
    """{its path in the copy: its path on the machine} of the entries of those kinds."""
    out = {}
    for name, src, keep, kind, _why in entries:
        if kind not in kinds or not src.exists():
            continue
        if src.is_file():
            out[name + "/" + src.name] = src
            continue
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
            for f in filenames:
                p = Path(dirpath) / f
                if keep is None or keep(p):
                    out[name + "/" + p.relative_to(src).as_posix()] = p
    return out


def _pack(src, keep, into):
    """A folder as one tar whose bytes depend only on its files' names and bytes. -> True when it is new or changed; the copy stands untouched otherwise."""
    into.parent.mkdir(parents=True, exist_ok=True)
    tmp = into.with_name(into.name + ".copying")
    with tarfile.open(tmp, "w", format=tarfile.GNU_FORMAT) as tar:
        for dirpath, dirnames, filenames in sorted(os.walk(src)):
            dirnames.sort()
            for f in sorted(filenames):
                p = Path(dirpath) / f
                if keep is None or keep(p):
                    info = tarfile.TarInfo(p.relative_to(src).as_posix())
                    info.size = p.stat().st_size
                    with open(p, "rb") as fh:
                        tar.addfile(info, fh)
    if into.exists() and _sha(tmp) == _sha(into):
        tmp.unlink()
        return False
    os.replace(tmp, into)
    return True


def unpack(tar_path, into):
    """A statements tar back into a folder."""
    with tarfile.open(tar_path) as tar:
        tar.extractall(into, filter="data")


def _git(dest, *args, work=None, check=True, env_more=None):
    e = dict(os.environ, GIT_DIR=str(Path(dest) / "orchard.git"), GIT_AUTHOR_NAME="orchard backup", GIT_AUTHOR_EMAIL="backup@orchard", GIT_COMMITTER_NAME="orchard backup", GIT_COMMITTER_EMAIL="backup@orchard", **(env_more or {}))
    if work is not None:
        e["GIT_WORK_TREE"] = str(work)
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.longpaths=true", "-c", "core.safecrlf=false", "-c", "core.protectNTFS=false", "-c", "safe.directory=*", *args], env=e, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (args[0], (r.stderr or r.stdout).strip()[-400:]))
    return r


def _init(dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "latest").mkdir(exist_ok=True)
    if not (dest / "orchard.git" / "HEAD").exists():
        _git(dest, "init", "--bare", "--initial-branch=main", str(dest / "orchard.git"))


def _same(src, dst):
    if not dst.exists():
        return False
    a, b = src.stat(), dst.stat()
    return a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime)


def run_pass(entries=None, dest=None, kinds=("work", "statements"), settings=None):
    """One pass: what changed copied to `latest` and committed, a file of the kinds looked at and gone from the machine gone from `latest` (its history stays). -> {commit: its hash or None for nothing new, files, changed, gone, moving}."""
    entries, dest = default_set() if entries is None else entries, Path(DEST if dest is None else dest)
    _init(dest)
    latest = dest / "latest"
    want = _files([e for e in entries if e[3] != "statements"], kinds)
    changed, moving = 0, []
    for name, src, keep, kind, _why in entries:
        if kind == "statements" and kind in kinds and src.exists():
            changed += 1 if _pack(src, keep, latest / "statements" / (name + ".tar")) else 0
    for rel, src in want.items():
        dst = latest / rel
        if _same(src, dst):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        before = src.stat()
        tmp = dst.with_name(dst.name + ".copying")
        shutil.copy2(src, tmp)
        if src.stat().st_mtime_ns != before.st_mtime_ns:      # it moved while it was read: the next pass takes it whole
            tmp.unlink()
            moving.append(rel)
            continue
        os.replace(tmp, dst)
        changed += 1
    tops = {name for name, _s, _k, kind, _w in entries if kind in kinds and kind != "statements"}
    gone = 0
    for top in tops:
        root = latest / top
        for dirpath, _dirnames, filenames in os.walk(root):
            for f in filenames:
                p = Path(dirpath) / f
                if p.relative_to(latest).as_posix() not in want and (p.name not in moving):
                    p.unlink()
                    gone += 1
    if not changed and not gone and (dest / "orchard.git" / "refs" / "heads" / "main").exists():
        return {"commit": None, "files": len(want), "changed": 0, "gone": 0, "moving": moving}   # nothing to ask git, each minute
    _git(dest, "add", "-A", work=latest)
    if _git(dest, "diff", "--cached", "--quiet", work=latest, check=False).returncode == 0 and (dest / "orchard.git" / "refs" / "heads" / "main").exists():
        return {"commit": None, "files": len(want), "changed": changed, "gone": gone, "moving": moving}
    _git(dest, "commit", "--allow-empty", "--no-gpg-sign", "-q", "-m", "%s: %d changed, %d gone" % (time.strftime("%Y-%m-%d %H:%M:%S"), changed, gone), work=latest)
    sha = _git(dest, "rev-parse", "HEAD").stdout.strip()
    remote = (_read(SETTINGS if settings is None else settings) or {}).get("remote")
    if remote:
        _git(dest, "push", "-q", remote, "main")
    return {"commit": sha, "files": len(want), "changed": changed, "gone": gone, "moving": moving}


def restore(into, rev="HEAD", dest=None):
    """A commit's files written into a folder, nothing else touched. -> its commit's hash."""
    dest, into = Path(DEST if dest is None else dest), Path(into)
    into.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        _git(dest, "read-tree", rev, env_more={"GIT_INDEX_FILE": str(Path(t) / "index")})
        _git(dest, "checkout-index", "-a", "-f", work=into, env_more={"GIT_INDEX_FILE": str(Path(t) / "index")})
    return _git(dest, "rev-parse", rev).stdout.strip()


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _tree(root):
    root = Path(root)
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}


def compare(a, b):
    """Two folders, file by file: -> [what differs]."""
    fa, fb = _tree(a), _tree(b)
    out = ["only in the first: " + k for k in sorted(set(fa) - set(fb))] + ["only in the second: " + k for k in sorted(set(fb) - set(fa))]
    return out + ["differs: " + k for k in sorted(set(fa) & set(fb)) if _sha(fa[k]) != _sha(fb[k])]


def restored_env(root):
    """The environment that points the app's readers at restored files."""
    root = Path(root)
    return {"ORCHARD_STRATEGIES": str(root / "library_data" / paths.STRATEGIES.name), "ORCHARD_MIXES": str(root / "library_data" / paths.MIXES.name), "ORCHARD_LINES": str(root / "library_data" / paths.LINES.name),
            "ORCHARD_BOOKS": str(root / "books"), "ORCHARD_STATE": str(root)}


def reading():
    """What the app reads from these files, through its own readers, as a digest of each, and one strategy's run: this process's environment says whose files. -> {what: its hash}."""
    import books as BK
    import exchange_time as XT
    import lines as LN
    import mix as MX
    import rule_strategy as RS
    import rules as RL
    import saved_strategies as SS
    import strategy as ST
    digest = lambda x: hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]
    saved, ledgers = SS.every(), {}
    for p in sorted(paths.books_dir().rglob("*")) if paths.books_dir().exists() else []:
        if p.is_file():
            ledgers[p.relative_to(paths.books_dir()).as_posix()] = _sha(p)
    out = {"strategies": digest(saved), "mixes": digest(MX.every()), "lines": digest(LN.every()), "books": digest(list(BK.book_rules())), "ledgers": digest(ledgers), "strategies held": len(saved), "ledger files": len(ledgers)}
    picks = sorted(n for n, r in saved.items() if isinstance(r.get("spec"), str) and r["spec"].startswith("rule:") and r.get("board"))     # a saved board: its run is a second over a handful of names
    if picks:
        spec = saved[picks[0]]["spec"]
        B = ST.book_fills(spec, RS.decision_res(RL.decode(spec), XT.size_named(1, "day")))
        out["a run"] = picks[0]
        out["its fills"] = digest({k: [[f["t"], f["side"], f["qty"], f["price"]] for f in v] for k, v in B["fills"].items()})
    return out


def _reading_of(env_more):
    """reading() in a process of its own, frozen as a proving instance is and with kept runs of its own, so nothing here is served from what the machine holds."""
    import proving
    with tempfile.TemporaryDirectory() as kept:
        e = dict(proving.env(), ORCHARD_KEPT=kept, **env_more)
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--reading"], env=e, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError("the reading: %s" % (r.stderr or r.stdout).strip()[-400:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def drill(dest=None):
    """THE RESTORE, TESTED: the newest commit restored into a scratch folder against `latest` byte for byte, git's own check of every object, and what the app reads from the restored files against what it reads from the machine's. -> {commit, files, differs, fsck, reading}; raises on a failure."""
    dest = Path(DEST if dest is None else dest)
    t0 = time.time()
    fsck = _git(dest, "fsck", "--no-progress", check=False)
    if fsck.returncode != 0:
        raise RuntimeError("git fsck: %s" % (fsck.stderr or fsck.stdout).strip()[-400:])
    with tempfile.TemporaryDirectory() as t:
        sha = restore(t, dest=dest)
        differs = compare(t, dest / "latest")
        if differs:
            raise RuntimeError("the restored commit differs from the latest copy: %s" % "; ".join(differs[:5]))
        files = len(_tree(t))
        read_copy, read_machine = _reading_of(restored_env(t)), _reading_of({})
    if read_copy != read_machine:
        raise RuntimeError("the restored files read differently: %s against %s" % (read_copy, read_machine))
    return {"commit": sha, "files": files, "reading": read_copy, "seconds": round(time.time() - t0, 1)}


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _said(path=None, **fields):
    path = Path(STATUS if path is None else path)
    d = dict(_read(path) or {}, **fields)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return d


def failing(path=None, now=None):
    """THE ALERT'S SENTENCE: None while copies stand and are fresh."""
    d = _read(STATUS if path is None else path)
    if d is None:
        return "no copy has been made on this machine"
    if d.get("error"):
        return "the last copy failed at %s: %s" % (d.get("error_at"), d["error"])
    if d.get("drill_error"):
        return "the last restore drill failed at %s: %s" % (d.get("drill_error_at"), d["drill_error"])
    age = (time.time() if now is None else now) - float(d.get("ok_ts") or 0)
    return "no copy for %d minutes" % (age // 60) if age > STALE_S else None


def pass_said(kinds=("work", "statements"), entries=None, dest=None, status=None, settings=None):
    """One pass, its word kept: a failure is said, never raised, so the loop lives to try again and the alert stands until a pass succeeds."""
    try:
        r = run_pass(entries, dest, kinds, settings)
    except Exception as ex:
        return _said(status, error="%s: %s" % (type(ex).__name__, str(ex)[:400]), error_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    fields = {"error": None, "ok_ts": time.time(), "ok_at": time.strftime("%Y-%m-%d %H:%M:%S"), "files": r["files"]}
    if r["commit"]:
        fields.update(commit=r["commit"], commit_at=time.strftime("%Y-%m-%d %H:%M:%S"), changed=r["changed"], gone=r["gone"])
    return _said(status, **fields)


def drill_said(dest=None, status=None):
    try:
        r = drill(dest)
    except Exception as ex:
        return _said(status, drill_error="%s: %s" % (type(ex).__name__, str(ex)[:600]), drill_error_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    return _said(status, drill_error=None, drill_at=time.strftime("%Y-%m-%d %H:%M:%S"), drill_commit=r["commit"], drill_files=r["files"], drill_seconds=r["seconds"], drill_reading=r["reading"])


def _below_normal():
    import ctypes
    if hasattr(ctypes, "windll"):
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)   # BELOW_NORMAL_PRIORITY_CLASS


def loop():
    """The machine's child: the work looked at each WORK_EVERY_S, the statements each STATEMENTS_EVERY_S, a drill each DRILL_EVERY_S, the drill in a process of its own so what it imports never stays."""
    _below_normal()
    last_st = last_drill = 0.0
    d = _read(STATUS)
    if d and d.get("drill_at"):
        last_drill = time.mktime(time.strptime(d["drill_at"], "%Y-%m-%d %H:%M:%S"))
    while True:
        now = time.time()
        said = pass_said(("work",))
        if now - last_st >= STATEMENTS_EVERY_S and not said.get("error"):
            said = pass_said(("statements",))
            if not said.get("error"):
                last_st = now
        if now - last_drill >= DRILL_EVERY_S and not said.get("error"):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--drill"], stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            last_drill = now
        time.sleep(WORK_EVERY_S)


def _selftest():
    """Hand folders with answers known by construction: nothing of the machine's is read and nothing leaves the scratch folder."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        work, dest, status, settings = t / "work", t / "disk2", t / "backup.json", t / "settings.json"
        (work / "sub").mkdir(parents=True)
        (work / "a.json").write_bytes(b'{"a": 1}\r\n')
        (work / "sub" / "b.txt").write_bytes(b"\x00\x01 bytes as they are\n")
        (work / "beat.log").write_text("noise", encoding="utf-8")
        (work / "keys.pem").write_text("a key", encoding="utf-8")
        beside = t / "secret.env"
        beside.write_text("a password", encoding="utf-8")
        said_dir = t / "said"
        (said_dir / "x").mkdir(parents=True)
        (said_dir / "CON.json").write_bytes(b'{"a word": "a name Windows reserves"}')
        (said_dir / "x" / "y.json").write_bytes(b"[1]")
        entries = [("w", work, lambda p: p.suffix not in (".log", ".pem"), "work", "x"), ("s", said_dir, None, "statements", "y")]
        r1 = run_pass(entries, dest, settings=settings)
        chk("a first pass commits what is named, the file beside it and a key among it not", r1["commit"] and sorted(_tree(dest / "latest")) == ["statements/s.tar", "w/a.json", "w/sub/b.txt"], sorted(_tree(dest / "latest")))
        r2 = run_pass(entries, dest, settings=settings)
        chk("nothing changed, no commit", r2["commit"] is None, r2)
        time.sleep(1.1)
        (work / "a.json").write_bytes(b'{"a": 2}\r\n')
        r3 = run_pass(entries, dest, ("work",), settings)
        chk("a change is a new commit, the older one still there; a kind not looked at stays as it stood", r3["commit"] and r3["commit"] != r1["commit"] and (dest / "latest" / "statements" / "s.tar").exists(), r3)
        (work / "sub" / "b.txt").unlink()
        r4 = run_pass(entries, dest, settings=settings)
        old, new = t / "old", t / "new"
        restore(old, r1["commit"], dest)
        restore(new, "HEAD", dest)
        chk("a restored older commit is that moment's files to the byte, a line ending and a deleted file included", (old / "w" / "a.json").read_bytes() == b'{"a": 1}\r\n' and (old / "w" / "sub" / "b.txt").read_bytes() == b"\x00\x01 bytes as they are\n", _tree(old))
        chk("the newest holds what the machine holds, the deleted file gone from it and from the latest copy", (new / "w" / "a.json").read_bytes() == b'{"a": 2}\r\n' and not (new / "w" / "sub" / "b.txt").exists() and r4["gone"] == 1 and not compare(new, dest / "latest"), compare(new, dest / "latest"))
        unpack(new / "statements" / "s.tar", t / "said_back")
        chk("a folder of statements comes back from its tar to the byte, a name Windows reserves included", not compare(said_dir, t / "said_back"), compare(said_dir, t / "said_back"))
        time.sleep(1.1)
        os.utime(said_dir / "x" / "y.json")
        chk("a statement rewritten with the same bytes is no change: the tar is a function of names and bytes", run_pass(entries, dest, ("statements",), settings)["commit"] is None)
        (said_dir / "x" / "y.json").write_bytes(b"[2]")
        chk("a statement changed is a new commit", run_pass(entries, dest, ("statements",), settings)["commit"])
        restore(new, "HEAD", dest)
        (new / "w" / "a.json").write_bytes(b"bent")
        chk("compare says what differs and what is only on one side", compare(new, dest / "latest") == ["differs: w/a.json"], compare(new, dest / "latest"))
        chk("git's own check of every object passes", _git(dest, "fsck", "--no-progress", check=False).returncode == 0)
        said = pass_said(("work",), entries, dest, status, settings)
        chk("a pass said: fresh and no alert", failing(status) is None and said.get("ok_ts"), said)
        chk("no copy for too long is an alert", "no copy" in (failing(status, now=time.time() + STALE_S + 60) or ""))
        blocked = t / "afile"
        blocked.write_text("a file where the disk should be", encoding="utf-8")
        said = pass_said(("work",), entries, blocked, status, settings)
        chk("a pass that fails is said, not raised, and the alert stands", said.get("error") and "failed" in (failing(status) or ""), said)
        pass_said(("work",), entries, dest, status, settings)
        chk("the next pass that succeeds clears it", failing(status) is None, failing(status))
        chk("a machine with no word yet says so", failing(t / "none.json") == "no copy has been made on this machine")
        _said(status, drill_error="a bent copy", drill_error_at="now")
        chk("a failed drill is an alert too", "drill failed" in (failing(status) or ""))
        far = t / "elsewhere.git"
        subprocess.run(["git", "init", "--bare", "-q", "--initial-branch=main", str(far)], check=True, stdin=subprocess.DEVNULL)
        r5 = run_pass(entries, dest, settings=settings)
        chk("with no remote set, nothing is pushed", r5["commit"] is None and not (far / "refs" / "heads" / "main").exists())
        settings.write_text(json.dumps({"remote": str(far)}), encoding="utf-8")
        (work / "a.json").write_bytes(b'{"a": 3}\r\n')
        os.utime(work / "a.json", (time.time() + 5, time.time() + 5))
        r6 = run_pass(entries, dest, settings=settings)
        got = subprocess.run(["git", "-c", "safe.directory=*", "--git-dir", str(far), "rev-parse", "main"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()
        chk("the off-machine copy is one setting: named, each commit goes there", r6["commit"] and got == r6["commit"], (r6, got))
    names = [e[0] for e in default_set()]
    chk("the set names nothing heavy and no login: not the candle archive, the world, the ring, the broker's folder, the environment", not any(str(e[1]).lower().endswith(("candles_archive", "world", "ring", "ibkr", ".env", "derived")) for e in default_set()) and {"library_data", "books", "state"} <= set(names), names)
    chk("every thing kept says why it cannot be made again", all(e[4] for e in default_set()))
    print("RESULT:", "ALL PASS" if not fails else "FAIL %d" % len(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--reading" in sys.argv:
        print(json.dumps(reading()))
    elif "--once" in sys.argv:
        print(json.dumps(pass_said(), indent=1))
        sys.exit(1 if failing() else 0)
    elif "--drill" in sys.argv:
        print(json.dumps(drill_said(), indent=1))
        sys.exit(1 if failing() else 0)
    elif "--loop" in sys.argv:
        loop()
    else:
        print(json.dumps(_read(STATUS), indent=1), "\nfailing:", failing())
