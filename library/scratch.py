"""A PROCESS'S SCRATCH ENDS WITH THE PROCESS (2026-12-15, the machine's temp folder held 99,879 rig folders and C: fell below the world's room):
whatever a process writes only for itself - a rig's hand stores, worlds and states, a with-block's folder, a library's temp file - lives in ONE
folder of its own, born with the process and removed when it ends. No code names a temp place of its own: this module is the only one that
touches tempfile, and its rig refuses any other file of the product's code that does.

  HANDED      the temp folder this process was handed (TMP / TEMP / TMPDIR), read once, before its own scratch stands in for it
  HOME        HANDED / "orchard-scratch": every process's scratch beside the others, each named by its process (procs.said: "pid@born")
  ROOT        this process's own scratch, HOME / <this process>: made at this module's first import, removed at the process's exit; from then on
              tempfile's own default is ROOT, so even a library's anonymous temp file lives and ends with the process
  folder(p)   a fresh folder in ROOT -> its path (text, as tempfile.mkdtemp says it): it lives until the process ends
  block(p)    a fresh folder in ROOT for a with-block (as tempfile.TemporaryDirectory): removed at the block's end

A PROCESS ENDED FROM OUTSIDE (a timed-out rig's tree, a server a rig stops, a process that leaves by os._exit) runs no exit of its own, so its
scratch is left - and every process's birth removes each entry of HOME whose process is provably gone (procs.gone: no process holds its pid, the
one holding it was born at another moment, or it exited) or that names no process. A process this one may not read is not gone: its scratch
stays. What cannot be removed now (a file another process holds) stays for a later birth, and never stops this one. So no scratch outlives its
process past the next birth that can remove it, and a living process's is never touched.
A CHILD HAS ITS OWN: a process this one starts is handed the same temp folder (nothing here changes TMP / TEMP / TMPDIR), so its scratch is a
sibling in HOME that ends with it - a child that outlives its starter on purpose (a release kept across the supervisor's restart, a research
bench) keeps its own scratch while it runs. What a person is pointed to after a failure is never scratch: it has a named home (paths).

Run: python scratch.py (the rig)."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import procs  # noqa: E402

HANDED = Path(tempfile.gettempdir()).resolve()
HOME = HANDED / "orchard-scratch"


def remove(path):
    """A SCRATCH FOLDER REMOVED WHOLE: a file marked read-only (git's objects are) is made writable and removed; a file another process still
    holds open is left - its folder is removed at a later birth, once no process runs that names it."""
    import stat

    def writable(fn, p_, _exc):
        try:
            os.chmod(p_, stat.S_IWRITE)
            fn(p_)
        except OSError:
            pass
    shutil.rmtree(path, onexc=writable)


def leave(q):
    """AN ENTRY OF HOME NO RUNNING PROCESS NAMES, TAKEN AWAY IF IT CAN BE NOW: a folder removed whole (remove), a stray file unlinked; what
    another process still holds stays for a later birth - a birth owes the sweep nothing, so nothing in HOME can stop a process from starting."""
    try:
        if q.is_dir():
            remove(q)
        else:
            q.unlink(missing_ok=True)
    except OSError:
        pass


def _stand():
    """THIS PROCESS'S SCRATCH, made once: every folder of HOME whose process no longer runs removed, this process's made, its removal at exit
    registered, and tempfile's default pointed at it -> the folder."""
    me = procs.said(procs.me())
    HOME.mkdir(parents=True, exist_ok=True)
    for q in HOME.iterdir():
        owner = procs.heard(q.name)
        if q.name != me and (owner is None or procs.gone(owner)):
            leave(q)
    root = HOME / me
    root.mkdir(exist_ok=True)
    atexit.register(remove, str(root))
    tempfile.tempdir = str(root)
    return root


ROOT = _stand()


def folder(prefix="orchard-"):
    """A FRESH FOLDER IN THIS PROCESS'S SCRATCH -> its path, as text: it lives until the process ends."""
    return tempfile.mkdtemp(prefix=prefix, dir=str(ROOT))


def block(prefix="orchard-"):
    """A FRESH FOLDER IN THIS PROCESS'S SCRATCH FOR A WITH-BLOCK: `with scratch.block() as d:` - d its path, as text; removed at the block's end."""
    return tempfile.TemporaryDirectory(prefix=prefix, dir=str(ROOT), ignore_cleanup_errors=True)


_RAW = r"""\btempfile\b|\bmkdtemp\b|\bmkstemp\b|\bTemporaryDirectory\b|\bNamedTemporaryFile\b|\bgettempdir\b|['"](?:TMP|TEMP|TMPDIR)['"]"""


def raw_makers(root, folders):
    """EVERY FILE OF THE PRODUCT'S CODE THAT NAMES A TEMP PLACE OF ITS OWN -> ["file:line: text"], each line of a .py file under `folders` that
    touches tempfile, a temp maker or the temp variables - none but this module's own."""
    import re
    raw, out = re.compile(_RAW), []
    for d in folders:
        for p in sorted((Path(root) / d).rglob("*.py")):
            if p.resolve() == Path(__file__).resolve():
                continue
            for n, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if raw.search(ln.split("#", 1)[0]):
                    out.append("%s:%d: %s" % (p.relative_to(root).as_posix(), n, ln.strip()[:160]))
    return out


def _selftest():
    import json
    import subprocess
    import paths
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (note,)))
        if not cond:
            fails.append(name)

    here = os.path.dirname(os.path.abspath(__file__))
    with block("orchard-scratch-rig-") as td:
        handed = Path(td) / "handed"                              # the temp folder the rig's children are handed: the rig's own, so HOME is theirs alone
        handed.mkdir()
        kid_env = dict(os.environ, TMP=str(handed), TEMP=str(handed), TMPDIR=str(handed))
        home = handed / "orchard-scratch"

        def kid(body, wait=True):
            code = "import sys, json, os, tempfile; sys.path.insert(0, %r); import scratch\n%s" % (here, body)
            p = subprocess.Popen([sys.executable, "-c", code], env=kid_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if wait:
                out, err = p.communicate(timeout=120)
                return p.returncode, out, err
            return p

        def held():
            return sorted(q.name for q in home.iterdir()) if home.exists() else []

        # A PROCESS THAT ENDS LEAVES NOTHING: folders, a with-block's, a raw tempfile of a library - all in its scratch, and its scratch gone.
        rc, out, err = kid("a = scratch.folder('x-'); open(os.path.join(a, 'f'), 'w').write('y' * 1000); os.chmod(os.path.join(a, 'f'), 0o444)\n"
                           "with scratch.block() as b: open(os.path.join(b, 'g'), 'w').write('z')\n"
                           "t = tempfile.NamedTemporaryFile(delete=False); t.write(b'q'); t.close()\n"
                           "print(json.dumps([str(scratch.HANDED), str(scratch.ROOT), a, t.name, tempfile.gettempdir()]))")
        said = json.loads(out.strip().splitlines()[-1]) if rc == 0 else None
        chk("A PROCESS'S SCRATCH IS ONE FOLDER OF ITS OWN: the folder handed is the one its starter was handed, its scratch is HOME/<pid@born>, and its folders and a library's raw temp file are in it",
            said is not None and Path(said[0]) == handed.resolve() and Path(said[1]).parent == home.resolve() and procs.heard(Path(said[1]).name) is not None
            and all(Path(x).resolve().is_relative_to(Path(said[1])) for x in said[2:]), (rc, said, err[-300:]))
        chk("...AND IT ENDS WITH THE PROCESS: after a run that made a folder holding a read-only file (as git's objects are), a with-block and a library's temp file, HOME holds nothing", held() == [], held())
        rc, out, err = kid("a = scratch.folder(); open(os.path.join(a, 'f'), 'w').write('y')\nraise SystemExit('a rig gone red')")
        chk("A FAILING PROCESS LEAVES NOTHING EITHER: it raised after writing, HOME holds nothing", rc != 0 and held() == [], (rc, held()))
        # A PROCESS ENDED FROM OUTSIDE runs no exit of its own: its scratch stays until the next birth; a living one's is never touched.
        alive_ = kid("open(os.path.join(scratch.folder(), 'f'), 'w').write('y'); print(scratch.ROOT.name, flush=True); import time; time.sleep(120)", wait=False)
        alive_name = alive_.stdout.readline().strip()
        killed = kid("f = os.path.join(scratch.folder(), 'f'); open(f, 'w').write('y'); os.chmod(f, 0o444); print(scratch.ROOT.name, flush=True); import time; time.sleep(120)", wait=False)
        killed_name = killed.stdout.readline().strip()
        procs.kill_tree(procs.of(killed.pid))
        killed.wait(timeout=30)
        left_by_kill = held()
        home.joinpath("nobody").mkdir()                           # a folder no process names is no one's
        rc, out, err = kid("print(scratch.ROOT.name)")
        after_birth = held()
        procs.kill_tree(procs.of(alive_.pid))
        alive_.wait(timeout=30)
        chk("A PROCESS ENDED FROM OUTSIDE leaves its scratch, and the next birth removes it (a read-only file in it too) and every folder no running process names - never a living process's",
            left_by_kill == sorted([alive_name, killed_name]) and rc == 0 and after_birth == [alive_name], (left_by_kill, after_birth, err[-300:]))
        # ANOTHER'S LEFTOVER CANNOT STOP A BIRTH: a stray file in HOME held open by another process - a process is born all the same and its
        # own scratch stands; released, a later birth removes it.
        stray = home / "stray.txt"
        holder = subprocess.Popen([sys.executable, "-c", "import sys, time; f = open(sys.argv[1], 'w'); print('held', flush=True); time.sleep(120)", str(stray)],
                                  stdout=subprocess.PIPE, text=True)
        holder.stdout.readline()
        rc_h, out_h, err_h = kid("print(scratch.ROOT.is_dir())")
        held_then = stray.exists()
        procs.kill_tree(procs.of(holder.pid))
        holder.wait(timeout=30)
        rc_r, out_r, err_r = kid("print(scratch.ROOT.is_dir())")
        chk("ANOTHER'S LEFTOVER CANNOT STOP A BIRTH: with a stray file in HOME held open by another process a process is born and its scratch stands; once released, a later birth removes it",
            rc_h == 0 and out_h.strip() == "True" and held_then and rc_r == 0 and not stray.exists() and held() == [], (rc_h, err_h[-300:], held_then, rc_r, held()))
        # WHAT CANNOT BE READ IS NOT GONE: a scratch named by a process this one may not open (Windows' System, pid 4) stays; a killed process
        # and a pid born at another moment are provably gone.
        if os.name == "nt":
            unreadable = home / procs.said(procs.Proc(4, 1))
            unreadable.mkdir()
            rc_u, out_u, err_u = kid("print(scratch.ROOT.is_dir())")
            stayed = unreadable.is_dir()
            leave(unreadable)
            sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            live_p = procs.of(sleeper.pid)
            other_birth = procs.Proc(live_p.pid, live_p.born + 1)
            live_gone, other_gone = procs.gone(live_p), procs.gone(other_birth)
            procs.kill_tree(live_p)
            sleeper.wait(timeout=30)
            chk("WHAT CANNOT BE READ IS NOT GONE: a scratch named by a process this one may not open stays through a birth (procs.running says False for it); "
                "a living process is not gone, the same pid at another birth is, and so is a process once ended",
                rc_u == 0 and stayed and not procs.running(procs.Proc(4, 1)) and not procs.gone(procs.Proc(4, 1)) and not live_gone and other_gone and procs.gone(live_p),
                (rc_u, stayed, live_gone, other_gone, procs.gone(live_p)))
        # A CHILD'S SCRATCH IS ITS OWN: a process started by a process with a scratch is handed the same folder, so its scratch is a sibling.
        inner = "import sys; sys.path.insert(0, %r); import scratch; print(scratch.ROOT)" % here
        rc, out, err = kid("import subprocess\nc = subprocess.run([sys.executable, '-c', %r], capture_output=True, text=True)\n"
                           "print(json.dumps([str(scratch.ROOT), c.stdout.strip()]))" % inner)
        pair = json.loads(out.strip().splitlines()[-1]) if rc == 0 else None
        chk("A CHILD'S SCRATCH IS ITS OWN: a sibling of its starter's in HOME, never inside it, so a child that outlives its starter keeps its own",
            pair is not None and Path(pair[0]).parent == Path(pair[1]).parent == home.resolve() and pair[0] != pair[1], (rc, pair, err[-300:]))
        chk("...and both end, and the births removed the scratch of the process ended from outside: HOME holds nothing", held() == [], held())
        # THE ONE MAKER: a file of the product's code that names a temp place of its own is refused by name.
        tree = Path(td) / "tree"
        (tree / "library").mkdir(parents=True)
        (tree / "library" / "good.py").write_text("import scratch\nd = scratch.folder('orchard-x-')\n", encoding="utf-8")
        (tree / "library" / "bad.py").write_text("import os\nimport tempfile\nd = tempfile.mkdtemp(prefix='orchard-x-')\nt = os.environ['TEMP']  # x\n", encoding="utf-8")
        got = raw_makers(tree, ("library",))
        chk("A FILE THAT MAKES A TEMP PLACE OF ITS OWN IS NAMED: the hand tree's raw import, raw maker and temp variable, and nothing of the file that asks scratch",
            [g.split(":")[:2] for g in got] == [["library/bad.py", "2"], ["library/bad.py", "3"], ["library/bad.py", "4"]], got)
    left = raw_makers(paths.ROOT, paths.CODE_FOLDERS)
    chk("NO FILE OF THE PRODUCT'S CODE MAKES A TEMP PLACE OF ITS OWN: every one asks scratch (%s)" % ", ".join(paths.CODE_FOLDERS), not left, "\n  " + "\n  ".join(left))
    print("FAIL" if fails else "PASS", "scratch: %d failing" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
