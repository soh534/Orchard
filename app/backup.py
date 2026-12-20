# -*- coding: utf-8 -*-
"""THE COPIES OF WHAT CANNOT BE MADE AGAIN (2026-11-05, standard devops practice: the saved work safe, 3-2-1 with a tested restore, in a repository of its own). Git is the tool: a commit never overwrites an older one, every byte is named by its hash, and a push is the off-machine copy.

  THE SAVED WORK LIVES IN ITS OWN REPOSITORY (paths.DATA_HOME, OrchardData beside the checkout's folder): the app reads and writes it there, and the first pass after its first save makes the folder a repository on main (_repository), as the mirror is made. A data pass commits what changed, a line per save and never in a save's way, copies in what lives elsewhere (copied_set) and pushes:
  always to a bare mirror on the other physical disk, and off the machine when SETTINGS says "push": a failed push is an alert, and the save and its commit stand.
  WHAT IS NOT FOR ANOTHER MACHINE stays on the other disk alone (default_set, the store orchard.git, `latest` the last copy as plain files): the sessions' memory and an exported conversation, the setup (paths.SETUP: the instructions, the editor's settings and guards, the design log - outside git), the studies' code, and what the vendor and the public tables said at a moment.
  A file is kept because it is named here, so a key, a login or a heavy store cannot arrive by being beside one: not the broker's folder, the world, the candle archive or the ring.
  A FOLDER OF STATEMENTS IS ONE TAR in the copy (statements/<name>.tar, its bytes a function of its files' names and bytes alone): 25,000 small files cost that disk minutes to write and to list, one at a time (measured 2026-11-05: over 570 s and not done), and git deltas a tar well.
  THE DRILL (drill): the data cloned from its farthest copy into a scratch folder against the repository, the other store restored against `latest`, git's own check of every object, and the app's readers and one saved board's run on the clone against the same on the machine's. A copy never restored is a hope. The loop runs one a day.
  ITS WORD is STATUS: failing() is the alert's sentence, None while copies stand and are fresh.

  python backup.py --selftest    the rig, by hand folders
  python backup.py --once        one pass of each now      --drill   one drill now      --loop   the machine's child      --status"""
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import fileio
import paths
import scratch  # noqa: E402
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

DEST_NAME = "OrchardBackup"                             # the copies' folder in the home folder, unless ORCHARD_BACKUP names another (docs/install.md says it: app/provision.py's rig holds the two equal)
DEST = Path(os.environ.get("ORCHARD_BACKUP") or (Path.home() / DEST_NAME))   # the other physical disk than the checkout's and the data's
STATUS = paths.LOCAL / "supervisor" / "backup.json"     # what the last passes and drill said: read by the alert
SETTINGS = paths.LOCAL / "supervisor" / "backup_settings.json"   # {"push": true}: the data goes off the machine to its origin. Set by the machine's owner; absent: nothing leaves
DATA_EVERY_S = 15                                       # a save reaches its commit within this
WORK_EVERY_S = 60
STATEMENTS_EVERY_S = 3600                               # they change with a refresh and are 25,000 files to read
DRILL_EVERY_S = 86400
STALE_S = 3 * STATEMENTS_EVERY_S                        # no pass this long while the loop should run: said as failing
PUSH_GRACE_S = 600                                      # a push failing this long is an alert: a moment without the network is not
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RELOAD_EXIT = 3                                         # 'code changed - start me again' (the supervisor's RELOAD_EXIT)


def _not_heartbeat(p):
    return p.name not in ("round.json", "session.json") and p.suffix != ".log"   # rewritten every round: a heartbeat, never work


def _a_script(p):
    return p.suffix in (".py", ".md", ".txt") and p.stat().st_size < 2_000_000   # a study's code and words; its results come back by running it


def copied_set():
    """What lives elsewhere and goes into the data repository as it changes: [(its folder there, the folder on the machine, which of its files, a kind, why it cannot be made again)]."""
    home = paths.CHECKOUT                                # the machine's checkout: a version's folder is its code alone
    return [("copied/state", paths.STATE / "state", _not_heartbeat, "work", "the books' ledgers and the account's: fills that happened once"),
            ("copied/research", home / "prototyping" / "researcher", None, "work", "the research runs' written results"),
            ("copied/lab", home / "lab", None, "work", "the lab's workspace"),
            ("copied/research_ledger", paths.RESEARCH / "ledger.jsonl", None, "work", "every judgment of a research bench: how many recipes were tried against a moment, which nothing can derive again")]


def default_set():
    """What stays on the other disk alone."""
    return [("studies", paths.LOCAL / "studies", _a_script, "work", "the studies' code and words, outside git"),
            ("conversation", paths.LOCAL / "investing_conversation.txt", None, "work", "an exported conversation: personal, so no further than this disk"),
            ("memory", paths.sessions_memory(), None, "work", "the sessions' memory: personal, the same")] + [
            ("setup/" + entry, paths.CHECKOUT / entry, None, "work", "the setup (instructions, the editor's settings and guards, the design log): the installation's own, outside git") for entry in paths.SETUP] + [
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
                if (keep is None or keep(p)) and not fileio.in_flight(p):   # a write under way is not a saved fact: the file it becomes comes in its own pass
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
                if (keep is None or keep(p)) and not fileio.in_flight(p):
                    info = tarfile.TarInfo(p.relative_to(src).as_posix())
                    info.size = p.stat().st_size
                    with open(p, "rb") as fh:
                        tar.addfile(info, fh)
    if into.exists() and _sha(tmp) == _sha(into):
        tmp.unlink()
        return False
    fileio.replace(tmp, into)
    return True


def unpack(tar_path, into):
    """A statements tar back into a folder."""
    with tarfile.open(tar_path) as tar:
        tar.extractall(into, filter="data")


GIT = ["git", "-c", "core.autocrlf=false", "-c", "core.longpaths=true", "-c", "core.safecrlf=false", "-c", "core.protectNTFS=false", "-c", "safe.directory=*"]   # the vendor has a ticker CON: a name git refuses on Windows by default


def _run(args, env=None, check=True, what=None):
    e = dict(os.environ, GIT_AUTHOR_NAME="orchard backup", GIT_AUTHOR_EMAIL="backup@orchard", GIT_COMMITTER_NAME="orchard backup", GIT_COMMITTER_EMAIL="backup@orchard", **(env or {}))
    r = subprocess.run(GIT + list(args), env=e, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (what or args[0], (r.stderr or r.stdout).strip()[-400:]))
    return r


def _git(dest, *args, work=None, check=True, env_more=None):
    """A git command on the other disk's store."""
    e = dict(env_more or {}, GIT_DIR=str(Path(dest) / "orchard.git"))
    if work is not None:
        e["GIT_WORK_TREE"] = str(work)
    return _run(args, e, check)


def _in(repo, *args, check=True):
    """A git command in a repository with a work tree."""
    return _run(("-C", str(repo)) + args, check=check, what=args[0])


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


def _sync(entries, kinds, root):
    """The named files into a folder, a file gone from the machine gone from it, a file moving while it is read - or gone between the listing and its read - left for the next pass (it comes whole, or not at all). -> (how many there are, changed, gone, moving)."""
    root = Path(root)
    want = _files([e for e in entries if e[3] != "statements"], kinds)
    changed, moving = 0, []
    for name, src, keep, kind, _why in entries:
        if kind == "statements" and kind in kinds and src.exists():
            changed += 1 if _pack(src, keep, root / "statements" / (name + ".tar")) else 0
    for rel, src in want.items():
        dst = root / rel
        tmp = dst.with_name(dst.name + ".copying")
        try:
            if _same(src, dst):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            before = src.stat()
            shutil.copy2(src, tmp)
            after = src.stat()
        except FileNotFoundError:                        # gone since the listing: its owner took it away (a rename, a delete); the next pass lists what is there
            tmp.unlink(missing_ok=True)
            moving.append(rel)
            continue
        if after.st_mtime_ns != before.st_mtime_ns:
            tmp.unlink()
            moving.append(rel)
            continue
        fileio.replace(tmp, dst)
        changed += 1
    gone = 0
    for name, _s, _k, kind, _w in entries:
        if kind not in kinds or kind == "statements":
            continue
        for dirpath, _dirnames, filenames in os.walk(root / name):
            for f in filenames:
                p = Path(dirpath) / f
                if p.relative_to(root).as_posix() not in want:
                    p.unlink()
                    gone += 1
    return len(want), changed, gone, moving


def run_pass(entries=None, dest=None, kinds=("work", "statements")):
    """One pass of what stays on the other disk: what changed copied to `latest` and committed. -> {commit: its hash or None for nothing new, files, changed, gone, moving}."""
    entries, dest = default_set() if entries is None else entries, Path(DEST if dest is None else dest)
    _init(dest)
    latest = dest / "latest"
    n, changed, gone, moving = _sync(entries, kinds, latest)
    has_head = (dest / "orchard.git" / "refs" / "heads" / "main").exists()
    if not changed and not gone and has_head:
        return {"commit": None, "files": n, "changed": 0, "gone": 0, "moving": moving}   # nothing to ask git, each minute
    _git(dest, "add", "-A", work=latest)
    if _git(dest, "diff", "--cached", "--quiet", work=latest, check=False).returncode == 0 and has_head:
        return {"commit": None, "files": n, "changed": changed, "gone": gone, "moving": moving}
    _git(dest, "commit", "--allow-empty", "--no-gpg-sign", "-q", "-m", "%s: %d changed, %d gone" % (time.strftime("%Y-%m-%d %H:%M:%S"), changed, gone), work=latest)
    return {"commit": _git(dest, "rev-parse", "HEAD").stdout.strip(), "files": n, "changed": changed, "gone": gone, "moving": moving}


def _pushes(settings=None):
    return bool((_read(SETTINGS if settings is None else settings) or {}).get("push"))


NOT_SAVED = ("*.lock", "*.copying", "*.tmp", "__pycache__/")   # what is never a saved fact in the data repository: the folder's lock (fileio.folder_lock), a copy under way (_sync), a write under way (fileio.in_flight), a cache


def _repository(home):
    """THE DATA REPOSITORY IS MADE WHERE IT IS FIRST NEEDED, by its owner, as the mirror is: the folder the saved work was written into made a
    repository on main, what is never a saved fact excluded in it (NOT_SAVED, in its own .git/info/exclude: nothing of the saved work's is
    rewritten). A repository whose HEAD is not main cannot take the commit the backup copies (the mirror and the origin are main): that is
    raised, with what mends it - nobody's branch is switched here."""
    if not (home / ".git").exists():
        _run(("init", "-q", "--initial-branch=main", str(home)), what="init")
    exclude = home / ".git" / "info" / "exclude"
    held = exclude.read_text(encoding="utf-8").splitlines() if exclude.exists() else []
    if any(p not in held for p in NOT_SAVED):
        exclude.parent.mkdir(parents=True, exist_ok=True)
        fileio.write_text(exclude, "\n".join(held + [p for p in NOT_SAVED if p not in held]) + "\n")
    on = _in(home, "symbolic-ref", "-q", "--short", "HEAD", check=False).stdout.strip()
    if on != "main":
        at = ("the branch %s" % on) if on else ("no branch (HEAD is detached at %s)" % _in(home, "rev-parse", "--short", "HEAD", check=False).stdout.strip())
        mend = "git -C \"%s\" switch main" % home if _in(home, "rev-parse", "--verify", "-q", "refs/heads/main", check=False).stdout.strip() else "git -C \"%s\" branch -m main" % home
        raise RuntimeError("the saved work in %s is on %s, not main: the backup commits and copies main alone, so nothing is committed or copied until it is on main (%s)" % (home, at, mend))


def _saved_head(home):
    """The data repository's newest commit on main, None while nothing has been committed (no folder, no repository, no commit yet)."""
    if not (home / ".git").exists():
        return None
    return _in(home, "rev-parse", "--verify", "-q", "refs/heads/main", check=False).stdout.strip() or None


def data_pass(home=None, entries=None, dest=None, settings=None):
    """One pass of the data repository: what lives elsewhere copied in, what changed committed, the mirror on the other disk brought up, and the origin when the settings say push. A failed push is returned, never raised: the save and its commit stand.
    No folder yet is nothing saved yet: nothing to copy, no fault (saved False). -> {saved, commit, files, push_error}."""
    home, dest = Path(paths.DATA_HOME if home is None else home), Path(DEST if dest is None else dest)
    if not home.exists():
        return {"saved": False, "commit": None, "files": 0, "push_error": None}
    _repository(home)
    n = _sync(copied_set() if entries is None else entries, ("work",), home)[0]
    commit = None
    said = _in(home, "status", "--porcelain").stdout
    if said.strip():
        _in(home, "add", "-A")
        names = [ln[3:].strip() for ln in said.splitlines()]
        _run(("-C", str(home), "commit", "--no-gpg-sign", "-q", "-m", "%s: %s%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), ", ".join(names[:4]), " and %d more" % (len(names) - 4) if len(names) > 4 else "")), what="commit")
        commit = _in(home, "rev-parse", "HEAD").stdout.strip()
    head = _saved_head(home)
    if not head:
        return {"saved": True, "commit": None, "files": n, "push_error": None}
    mirror = dest / "orchard_data.git"
    if not (mirror / "HEAD").exists():
        dest.mkdir(parents=True, exist_ok=True)
        _run(("init", "--bare", "-q", "--initial-branch=main", str(mirror)))
    if _run(("--git-dir", str(mirror), "rev-parse", "--verify", "-q", "main"), check=False).stdout.strip() != head:
        _in(home, "push", "-q", str(mirror), "main")
    push_error = None
    if _pushes(settings):
        r = _in(home, "rev-list", "--count", "origin/main..main", check=False)
        if r.returncode != 0 or r.stdout.strip() != "0":
            p = _in(home, "push", "-q", "origin", "main", check=False)
            if p.returncode != 0:
                push_error = (p.stderr or p.stdout).strip()[-300:]
    return {"saved": True, "commit": commit, "files": n, "push_error": push_error}


def restore(into, rev="HEAD", dest=None):
    """A commit of the other disk's store written into a folder, nothing else touched. -> its commit's hash."""
    dest, into = Path(DEST if dest is None else dest), Path(into)
    into.mkdir(parents=True, exist_ok=True)
    with scratch.block() as t:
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
    """{its path: the file} of every saved fact under a folder: not git's own, nothing NOT_SAVED names."""
    root = Path(root)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git" and d + "/" not in NOT_SAVED]
        for f in filenames:
            if not any(fnmatch.fnmatch(f, n) for n in NOT_SAVED):
                p = Path(dirpath) / f
                out[p.relative_to(root).as_posix()] = p
    return out


def compare(a, b):
    """Two folders, file by file: -> [what differs]."""
    fa, fb = _tree(a), _tree(b)
    out = ["only in the first: " + k for k in sorted(set(fa) - set(fb))] + ["only in the second: " + k for k in sorted(set(fb) - set(fa))]
    return out + ["differs: " + k for k in sorted(set(fa) & set(fb)) if _sha(fa[k]) != _sha(fb[k])]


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
        if p.is_file() and _not_heartbeat(p):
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
    with scratch.block() as kept:
        e = dict(proving.env(), ORCHARD_KEPT=kept, **env_more)
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--reading"], env=e, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("the reading: %s" % (r.stderr or r.stdout).strip()[-400:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def drill(dest=None, home=None, settings=None):
    """THE RESTORE, TESTED: the data cloned from its farthest copy into a scratch folder against the repository byte for byte; the other store's newest commit against `latest`; git's own check of every object in both; and what the app reads from the clone against what it reads from the machine's.
    While nothing of the saved work has been committed (_saved_head) there is no data to restore: the other store alone is drilled. -> {commit, files, from, reading} (commit None: no saved work yet); raises on a failure."""
    dest, home = Path(DEST if dest is None else dest), Path(paths.DATA_HOME if home is None else home)
    t0 = time.time()
    saved = _saved_head(home)
    for fsck in [_git(dest, "fsck", "--no-progress", check=False)] + ([_in(home, "fsck", "--no-progress", check=False)] if saved else []):
        if fsck.returncode != 0:
            raise RuntimeError("git fsck: %s" % (fsck.stderr or fsck.stdout).strip()[-400:])
    with scratch.block() as t:
        store = Path(t) / "store"
        restore(store, dest=dest)
        differs = compare(store, dest / "latest")
        if differs:
            raise RuntimeError("the store's newest commit differs from the latest copy: %s" % "; ".join(differs[:5]))
        if not saved:
            return {"commit": None, "files": 0, "from": None, "reading": None, "seconds": round(time.time() - t0, 1)}
        far = _in(home, "remote", "get-url", "origin").stdout.strip() if _pushes(settings) else str(dest / "orchard_data.git")
        clone = Path(t) / "clone"
        _run(("clone", "-q", far, str(clone)), what="clone")
        if _in(clone, "rev-parse", "HEAD").stdout.strip() != _in(home, "rev-parse", "HEAD").stdout.strip():
            raise RuntimeError("%s is behind the repository" % far)
        differs = compare(clone, home)
        if differs and not _in(home, "status", "--porcelain").stdout.strip():
            raise RuntimeError("the clone differs from the repository: %s" % "; ".join(differs[:5]))
        files = len(_tree(clone))
        read_copy, read_machine = _reading_of({"ORCHARD_DATA": str(clone), "ORCHARD_STATE": str(clone / "copied")}), _reading_of({})
    if read_copy != read_machine:
        raise RuntimeError("the restored files read differently: %s against %s" % (read_copy, read_machine))
    return {"commit": _in(home, "rev-parse", "HEAD").stdout.strip(), "files": files, "from": far, "reading": read_copy, "seconds": round(time.time() - t0, 1)}


def _read(path):
    """THE WORD AS WRITTEN, None when there is none (2026-11-09: ABSENT AND UNREADABLE ARE TWO FACTS - the read went around fileio, met the
    loop's replace mid-swap, and its refusal was said as "no copy has been made", five times since 11-07): read the one way (fileio: a read
    meeting the replace is tried again), a word that cannot be read raises."""
    try:
        return fileio.read_json(path)
    except FileNotFoundError:
        return None


def _said(path=None, **fields):
    """The word with these fields, written the one way (fileio: its own temp name, the replace tried again while a reader holds the file -
    the loop's raw replace was refused by the supervisor's read and the child died at 2026-11-09 22:07:46); a word that cannot be read
    raises here, never written over as if it had held nothing."""
    path = Path(STATUS if path is None else path)
    d = dict(_read(path) or {}, **fields)
    fileio.write_json(path, d, indent=1)
    return d


def failing(path=None, now=None):
    """THE ALERT'S SENTENCE: None while copies stand and are fresh."""
    try:
        d = _read(STATUS if path is None else path)
    except Exception as ex:
        return "the backup's word could not be read: %s: %s" % (type(ex).__name__, str(ex)[:300])
    now = time.time() if now is None else now
    if d is None:
        return "no copy has been made on this machine"
    if d.get("data_error"):
        return "the saved work's last commit failed at %s: %s" % (d.get("data_error_at"), d["data_error"])
    if d.get("error"):
        return "the last copy failed at %s: %s" % (d.get("error_at"), d["error"])
    if d.get("drill_error"):
        return "the last restore drill failed at %s: %s" % (d.get("drill_error_at"), d["drill_error"])
    if d.get("push_error") and now - float(d.get("push_since") or now) > PUSH_GRACE_S:
        return "the saved work has not reached its origin for %d minutes (each save stands and is committed here): %s" % ((now - float(d["push_since"])) // 60, d["push_error"])
    for when in ("ok_ts", "data_ok_ts"):
        if now - float(d.get(when) or 0) > STALE_S:
            return "no copy for %d minutes" % ((now - float(d.get(when) or 0)) // 60)
    return None


def pass_said(kinds=("work", "statements"), entries=None, dest=None, status=None):
    """One pass of the other disk's store, its word kept: a failure is said, never raised, so the loop lives to try again and the alert stands until a pass succeeds."""
    try:
        r = run_pass(entries, dest, kinds)
    except Exception as ex:
        return _said(status, error="%s: %s" % (type(ex).__name__, str(ex)[:400]), error_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    fields = {"error": None, "ok_ts": time.time(), "ok_at": time.strftime("%Y-%m-%d %H:%M:%S"), "files": r["files"]}
    if r["commit"]:
        fields.update(commit=r["commit"], commit_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    return _said(status, **fields)


def data_said(home=None, entries=None, dest=None, status=None, settings=None):
    """One data pass, its word kept."""
    try:
        r = data_pass(home, entries, dest, settings)
    except Exception as ex:
        return _said(status, data_error="%s: %s" % (type(ex).__name__, str(ex)[:400]), data_error_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    was = _read(STATUS if status is None else status) or {}
    fields = {"data_error": None, "data_ok_ts": time.time(), "data_ok_at": time.strftime("%Y-%m-%d %H:%M:%S"), "data_saved": r["saved"], "data_files": r["files"], "push_error": r["push_error"], "push_since": (was.get("push_since") or time.time()) if r["push_error"] else None}
    if r["commit"]:
        fields.update(data_commit=r["commit"], data_commit_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    return _said(status, **fields)


def drill_said(dest=None, status=None):
    try:
        r = drill(dest)
    except Exception as ex:
        return _said(status, drill_error="%s: %s" % (type(ex).__name__, str(ex)[:600]), drill_error_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    return _said(status, drill_error=None, drill_at=time.strftime("%Y-%m-%d %H:%M:%S"), drill_commit=r["commit"], drill_files=r["files"], drill_from=r["from"], drill_seconds=r["seconds"], drill_reading=r["reading"])


def loop():
    """The machine's child: the saved work each DATA_EVERY_S, the other disk's work each WORK_EVERY_S and its statements each STATEMENTS_EVERY_S, a drill each DRILL_EVERY_S in a process of its own so what it imports never stays."""
    import procs
    sup = procs.starter(os.environ.get("ORCHARD_SUP_PID"))   # the supervisor that started this process, read once at its start
    born = procs.head(HERE.parent)
    last_work = last_st = last_drill = 0.0
    d = _read(STATUS)
    if d and d.get("drill_at"):
        last_drill = time.mktime(time.strptime(d["drill_at"], "%Y-%m-%d %H:%M:%S"))
    while True:
        if sup is not None and not procs.running(sup):
            os._exit(0)                                  # the supervisor gone: nothing lingers
        if procs.head(HERE.parent) != born:
            os._exit(RELOAD_EXIT)                        # the code changed: the supervisor starts it again
        now = time.time()
        said = data_said()
        if now - last_work >= WORK_EVERY_S:
            said = pass_said(("work",))                  # the work first and alone: a first copy of the statements never holds it back
            last_work = now
            if now - last_st >= STATEMENTS_EVERY_S and not said.get("error"):
                said = pass_said(("statements",))
                if not said.get("error"):
                    last_st = now
        if now - last_drill >= DRILL_EVERY_S and not said.get("error") and not said.get("data_error"):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--drill"], stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            last_drill = now
        time.sleep(DATA_EVERY_S)


def _selftest():
    """Hand folders with answers known by construction: nothing of the machine's is read and nothing leaves the scratch folder."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    with scratch.block() as t:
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
        r1 = run_pass(entries, dest)
        chk("a first pass commits what is named, the file beside it and a key among it not", r1["commit"] and sorted(_tree(dest / "latest")) == ["statements/s.tar", "w/a.json", "w/sub/b.txt"], sorted(_tree(dest / "latest")))
        r2 = run_pass(entries, dest)
        chk("nothing changed, no commit", r2["commit"] is None, r2)
        time.sleep(1.1)
        (work / "a.json").write_bytes(b'{"a": 2}\r\n')
        r3 = run_pass(entries, dest, ("work",))
        chk("a change is a new commit, the older one still there; a kind not looked at stays as it stood", r3["commit"] and r3["commit"] != r1["commit"] and (dest / "latest" / "statements" / "s.tar").exists(), r3)
        (work / "sub" / "b.txt").unlink()
        r4 = run_pass(entries, dest)
        old, new = t / "old", t / "new"
        restore(old, r1["commit"], dest)
        restore(new, "HEAD", dest)
        chk("a restored older commit is that moment's files to the byte, a line ending and a deleted file included", (old / "w" / "a.json").read_bytes() == b'{"a": 1}\r\n' and (old / "w" / "sub" / "b.txt").read_bytes() == b"\x00\x01 bytes as they are\n", _tree(old))
        chk("the newest holds what the machine holds, the deleted file gone from it and from the latest copy", (new / "w" / "a.json").read_bytes() == b'{"a": 2}\r\n' and not (new / "w" / "sub" / "b.txt").exists() and r4["gone"] == 1 and not compare(new, dest / "latest"), compare(new, dest / "latest"))
        unpack(new / "statements" / "s.tar", t / "said_back")
        chk("a folder of statements comes back from its tar to the byte, a name Windows reserves included", not compare(said_dir, t / "said_back"), compare(said_dir, t / "said_back"))
        time.sleep(1.1)
        os.utime(said_dir / "x" / "y.json")
        chk("a statement rewritten with the same bytes is no change: the tar is a function of names and bytes", run_pass(entries, dest, ("statements",))["commit"] is None)
        (said_dir / "x" / "y.json").write_bytes(b"[2]")
        chk("a statement changed is a new commit", run_pass(entries, dest, ("statements",))["commit"])
        restore(new, "HEAD", dest)
        (new / "w" / "a.json").write_bytes(b"bent")
        chk("compare says what differs and what is only on one side", compare(new, dest / "latest") == ["differs: w/a.json"], compare(new, dest / "latest"))
        chk("git's own check of every object passes", _git(dest, "fsck", "--no-progress", check=False).returncode == 0)

        # the data repository: a save, its commit, the mirror, and the origin only when the settings say push
        origin = t / "origin.git"
        _run(("init", "--bare", "-q", "--initial-branch=main", str(origin)))
        home = t / "OrchardData"
        _run(("clone", "-q", str(origin), str(home)), check=False)
        _in(home, "checkout", "-q", "-b", "main", check=False)
        (home / "saved.json").write_bytes(b'{"mine": 1}\n')
        (home / "saved.json.lock").write_bytes(b"")
        (home / ".gitignore").write_bytes(b"*.lock\n*.copying\n")
        ledgers = t / "ledgers"
        ledgers.mkdir()
        (ledgers / "fills.jsonl").write_bytes(b'{"fill": 1}\n')
        (ledgers / "fills.jsonl.77.88.tmp").write_bytes(b'{"fi')                       # a write under way beside it (fileio._tmp's name)
        copied = [("copied/state", ledgers, None, "work", "z")]
        disk = t / "disk3"
        origin_head = lambda: _run(("--git-dir", str(origin), "rev-parse", "--verify", "-q", "main"), check=False).stdout.strip()
        mirror_head = lambda: _run(("--git-dir", str(disk / "orchard_data.git"), "rev-parse", "--verify", "-q", "main"), check=False).stdout.strip()
        d1 = data_pass(home, copied, disk, settings)
        chk("a data pass commits the save and what lives elsewhere, and brings the mirror up", d1["commit"] and mirror_head() == d1["commit"] and (home / "copied" / "state" / "fills.jsonl").exists() and "saved.json" in _in(home, "ls-files").stdout and "lock" not in _in(home, "ls-files").stdout, d1)
        chk("with push not set, nothing goes to the origin", origin_head() == "" and not _pushes(settings), origin_head())
        chk("A WRITE UNDER WAY IS NOT COPIED (2026-11-06): a part-written file beside the ledger stays out of the copy and the commit", not (home / "copied" / "state" / "fills.jsonl.77.88.tmp").exists() and ".tmp" not in _in(home, "ls-files").stdout)
        chk("nothing changed, no commit", data_pass(home, copied, disk, settings)["commit"] is None)
        vs, vd = t / "vsrc", t / "vdst"
        vs.mkdir()
        (vs / "a.json").write_bytes(b"1")
        (vs / "b.json").write_bytes(b"2")
        same_was = globals()["_same"]
        globals()["_same"] = lambda s_, d_: (s_.unlink() if s_.name == "b.json" else None, same_was(s_, d_))[1]   # b.json taken away by its owner between the listing and its read
        try:
            vgot = _sync([("v", vs, None, "work", "z")], ("work",), vd)
        finally:
            globals()["_same"] = same_was
        chk("A FILE GONE BETWEEN THE LISTING AND ITS READ is left for the next pass, the rest copied, nothing failed", (vd / "v" / "a.json").exists() and not (vd / "v" / "b.json").exists() and vgot[3] == ["v/b.json"], vgot)
        settings.write_text(json.dumps({"push": True}), encoding="utf-8")
        d2 = data_pass(home, copied, disk, settings)
        chk("with push set, the commits reach the origin", origin_head() == d1["commit"] and d2["push_error"] is None, (origin_head(), d2))
        (home / "saved.json").write_bytes(b'{"mine": 2}\n')
        moved = t / "origin_away.git"
        origin.rename(moved)
        said = data_said(home, copied, disk, status, settings)
        c3 = said.get("data_commit")
        chk("a failed push is said, the save and its commit stand, the mirror has it", said.get("push_error") and (home / "saved.json").read_bytes() == b'{"mine": 2}\n' and c3 and mirror_head() == c3 and said.get("data_error") is None, said)
        run_ok = pass_said(("work",), entries, dest, status)
        chk("...and is no alert for a moment without the network", failing(status) is None, (failing(status), run_ok.get("error")))
        chk("...and is one when it lasts", "has not reached its origin" in (failing(status, now=time.time() + PUSH_GRACE_S + 60) or ""), failing(status, now=time.time() + PUSH_GRACE_S + 60))
        moved.rename(origin)
        said = data_said(home, copied, disk, status, settings)
        chk("the next pass that can push does, and the alert goes", origin_head() == c3 and not said.get("push_error") and failing(status) is None, (origin_head(), said.get("push_error")))
        clone = t / "clone"
        _run(("clone", "-q", str(origin), str(clone)))
        chk("a clone of the origin is the repository to the byte", not compare(clone, home), compare(clone, home))
        chk("no copy for too long is an alert", "no copy" in (failing(status, now=time.time() + STALE_S + 60) or ""))
        blocked = t / "afile"
        blocked.write_text("a file where the disk should be", encoding="utf-8")
        said = pass_said(("work",), entries, blocked, status)
        chk("a pass that fails is said, not raised, and the alert stands", said.get("error") and "failed" in (failing(status) or ""), said)
        pass_said(("work",), entries, dest, status)
        chk("the next pass that succeeds clears it", failing(status) is None, failing(status))

        # THE DATA REPOSITORY IS MADE WHERE IT IS FIRST NEEDED: a fresh machine's saved work, as the app's first save leaves it
        nopush, fresh_said = t / "nopush.json", t / "fresh.json"
        pass_said(("work",), entries, dest, fresh_said)
        said = data_said(t / "nothing_saved", copied, t / "disk_fresh", fresh_said, nopush)
        chk("NO SAVED WORK YET IS NO FAULT: no folder, nothing made, nothing copied, the pass says so and the alert stays quiet",
            said.get("data_error") is None and said.get("data_saved") is False and not (t / "nothing_saved").exists() and not (t / "disk_fresh").exists() and failing(fresh_said) is None, (said, failing(fresh_said)))
        try:
            nothing_drilled = drill(dest, t / "nothing_saved", nopush)
        except Exception as ex:
            nothing_drilled = {"raised": "%s: %s" % (type(ex).__name__, ex)}
        chk("...and the drill restores the other store alone, the saved work's part not asked", nothing_drilled.get("commit", "") is None and nothing_drilled.get("from", "") is None, nothing_drilled)
        plain = t / "fresh"
        plain.mkdir()
        (plain / "saved_strategies_5.json").write_bytes(b'{"first": 1}\n')
        lock = fileio.folder_lock(plain / "saved_strategies_5.json")
        with lock:
            (plain / "saved_strategies_5.json.1.2.tmp").write_bytes(b'{"fi')                # a save under way, its folder's lock held
            said = data_said(plain, copied, t / "disk_fresh", fresh_said, nopush)
        fresh_head = _saved_head(plain)
        fresh_files = _in(plain, "ls-files", check=False).stdout.split()
        chk("A PLAIN FOLDER OF SAVED WORK BECOMES THE DATA REPOSITORY, on main, and the same pass commits the save and brings the mirror up",
            said.get("data_error") is None and said.get("data_saved") is True and fresh_head and said.get("data_commit") == fresh_head
            and _run(("--git-dir", str(t / "disk_fresh" / "orchard_data.git"), "rev-parse", "--verify", "-q", "main"), check=False).stdout.strip() == fresh_head
            and "saved_strategies_5.json" in fresh_files and failing(fresh_said) is None, (said, fresh_files, failing(fresh_said)))
        chk("...what is never a saved fact stays out of it: the folder's lock and a write under way", fresh_files == ["copied/state/fills.jsonl", "saved_strategies_5.json"], fresh_files)
        branch = t / "on_trunk"
        _run(("init", "-q", "--initial-branch=trunk", str(branch)))
        (branch / "saved_mixes.json").write_bytes(b"{}\n")
        said = data_said(branch, copied, t / "disk_trunk", fresh_said, nopush)
        why = failing(fresh_said) or ""
        chk("A REPOSITORY NOT ON MAIN SAYS SO: nothing committed on the other branch, nothing copied, and the alert names the branch and what mends it",
            said.get("data_error") and "on the branch trunk, not main" in why and "branch -m main" in why and not _saved_head(branch)
            and _in(branch, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.strip() == "" and not (t / "disk_trunk").exists(), (said, why))
        _in(branch, "branch", "-m", "main")
        said = data_said(branch, copied, t / "disk_trunk", fresh_said, nopush)
        chk("...and once it is on main the next pass commits, copies and the alert goes", said.get("data_error") is None and _saved_head(branch) and failing(fresh_said) is None, (said, failing(fresh_said)))
        none_cfg = t / "no_identity.gitconfig"
        none_cfg.write_bytes(b"")
        was = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
        os.environ.update(GIT_CONFIG_GLOBAL=str(none_cfg), GIT_CONFIG_NOSYSTEM="1")       # a machine whose git knows no one
        try:
            (branch / "saved_mixes.json").write_bytes(b'{"a": 1}\n')
            said = data_said(branch, copied, t / "disk_trunk", fresh_said, nopush)
        finally:
            for k, v in was.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        chk("A MACHINE WHOSE GIT KNOWS NO ONE COMMITS ALL THE SAME: the backup names the author of its commits", said.get("data_error") is None and said.get("data_commit") == _saved_head(branch)
            and _in(branch, "log", "-1", "--format=%an").stdout.strip() == "orchard backup", said)
        chk("a machine with no word yet says so", failing(t / "none.json") == "no copy has been made on this machine")
        data_said(home, copied, disk, status, settings)
        _said(status, drill_error="a bent copy", drill_error_at="now")
        chk("a failed drill is an alert too", "drill failed" in (failing(status) or ""))

        # A READ MEETING THE REPLACE (2026-11-09, five false alerts since 11-07 and a crash of the child at 22:07:46): the supervisor reads the
        # word while the loop replaces it - a writer and a reader at once, as the machine runs them, for three seconds
        import threading
        race = t / "race.json"
        pass_said(("work",), entries, dest, race)
        data_said(home, copied, disk, race, settings)
        seen, raised, stop = [], [], threading.Event()

        def writer():
            k = 0
            while not stop.is_set():
                try:
                    _said(race, beat=k)
                except Exception as ex:
                    raised.append("%s: %s" % (type(ex).__name__, ex))
                k += 1

        def reader():
            while not stop.is_set():
                try:
                    seen.append(failing(race))
                except Exception as ex:
                    raised.append("%s: %s" % (type(ex).__name__, ex))
        th = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for x in th:
            x.start()
        time.sleep(3)
        stop.set()
        for x in th:
            x.join()
        chk("A READ MEETING THE REPLACE IS NO 'NO COPY': a reader beside a writer for three seconds hears only that the copies stand, and the writer is never refused", len(seen) > 100 and all(w is None for w in seen) and not raised,
            "%d reads, %d said something: %s | refused: %s" % (len(seen), sum(1 for w in seen if w is not None), sorted(set(w for w in seen if w))[:3], raised[:3]))
        bent = t / "bent.json"
        bent.write_text('{"ok_ts": 1', encoding="utf-8")
        said_bent = failing(bent)
        chk("ABSENT AND UNREADABLE ARE TWO FACTS: a word that cannot be read says so, with why - never that no copy was made", said_bent is not None and "could not be read" in said_bent and "no copy" not in said_bent, said_bent)
        try:
            _said(bent, beat=1)
            kept = "written over"
        except ValueError:
            kept = bent.read_text(encoding="utf-8")
        chk("...and a pass never writes its word over one it could not read (what it held is not lost as if it were nothing)", kept == '{"ok_ts": 1', kept)
    every = default_set() + copied_set()
    names = [e[0] for e in every]
    chk("the sets name nothing heavy and no login: not the candle archive, the world, the ring, the broker's folder, the environment", not any(str(e[1]).lower().endswith(("candles_archive", "world", "ring", "ibkr", ".env", "derived")) for e in every) and {"copied/state", "memory"} <= set(names), names)
    chk("what is personal stays off the origin's set", not any(n in ("memory", "conversation") for n, *_r in copied_set()))
    chk("every thing kept says why it cannot be made again", all(e[4] for e in every))
    memory = dict((e[0], e[1]) for e in every)["memory"]
    chk("THE SESSIONS' MEMORY IS DERIVED FROM THE MACHINE'S CHECKOUT, never written: its folder is named by the checkout's path, each character not a letter or a digit a '-'",
        memory == paths.sessions_memory(paths.CHECKOUT) and paths.sessions_memory("/srv/orchard.v2").parent.name == "-srv-orchard-v2" and paths.sessions_memory("/srv/orchard.v2").parent.parent.name == "projects", memory)
    chk("...and a machine with no such folder copies nothing for it", _files([("memory", paths.sessions_memory("/no/such/checkout"), None, "work", "z")], ("work",)) == {})
    setup = {e[0]: (e[1], e[3]) for e in default_set() if e[0].startswith("setup/")}
    chk("THE SETUP IS KEPT HERE, outside git: every entry of paths.SETUP is an item of the set, from the machine's checkout, a work item - and none goes to the origin's set",
        setup == {"setup/" + entry: (paths.CHECKOUT / entry, "work") for entry in paths.SETUP} and not any(n.startswith("setup/") for n, *_r in copied_set()), setup)
    print("RESULT:", "ALL PASS" if not fails else "FAIL %d" % len(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--reading" in sys.argv:
        print(json.dumps(reading()))
    elif "--once" in sys.argv:
        print(json.dumps(data_said(), indent=1))
        print(json.dumps(pass_said(), indent=1))
        sys.exit(1 if failing() else 0)
    elif "--drill" in sys.argv:
        print(json.dumps(drill_said(), indent=1))
        sys.exit(1 if failing() else 0)
    elif "--loop" in sys.argv:
        loop()
    else:
        print(json.dumps(_read(STATUS), indent=1), "\nfailing:", failing())
