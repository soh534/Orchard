"""A RELEASE A RIG WALKS: app/serve.py as it is, in a process that cannot reach past the rig. A rig that asks every route of a real release asks those
that act on the computer too - and the day the door it proves is broken, they answer. So nothing outside is there to be reached:

- a write that is this computer's alone (serve.WRITES) is a stand-in that says it was reached and does nothing; /landing alone is real, at the
  server's own port, where a landing is handed over;
- a process is started only if it is the release's own compute child or a question to git, and ended only if it is of the release's own tree:
  anything else is refused where Python starts it or procs ends it, whatever code asked;
- the commit the checkout is at is a hand one (COMMIT): a release says which it is, and no rig's outcome hangs on which.

Each thing reached or refused is a line of `reached(state)`, which a rig holds to what it meant to reach.

Run: python rig_release.py <serve.py's own words>   (its state is ORCHARD_STATE)
     python rig_release.py --selftest"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "library")]
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
STARTS = ("subprocess.Popen", "_winapi.CreateProcess", "os.system", "os.startfile", "os.exec", "os.posix_spawn", "os.spawn", "webbrowser.open")


COMMIT = "c0" * 20                                    # the commit of a rig's release


class Outside(RuntimeError):
    """A rig's release asked for something outside the rig."""


def _file(state):
    return Path(state) / "rig-reached.txt"


def reached(state):
    """What the releases under `state` reached that a rig stands in for, in order: "route /x" and "start ..." and "end ..."."""
    try:
        return _file(state).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


def _say(line):
    f = _file(os.environ["ORCHARD_STATE"])
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as out:
        out.write(line.replace("\n", " ")[:400] + "\n")


def _own(line):
    """Is this command line the release's own: its compute child, or a question to git?"""
    words = line if isinstance(line, str) else subprocess.list2cmdline([str(w) for w in line])
    return words.startswith((subprocess.list2cmdline([sys.executable]) + " ", '"%s" ' % sys.executable)) and "serve.py" in words and "--compute " in words + " " or words.startswith("git ")


def hand_commit():
    """From here the checkout this process runs from is at COMMIT, whoever asks (procs.head)."""
    import procs
    real = procs.head
    procs.head = lambda root: COMMIT if Path(root).resolve() == HERE.parent else real(root)


def shut():
    """From here this process starts and ends nothing that is not its own, and asks no one which commit it is."""
    import procs
    hand_commit()
    import threading
    here = threading.local()                          # due: this thread's Popen was let by, and the one CreateProcess it goes through is still to come

    def started(event, args):
        if event not in STARTS:
            return
        if event == "subprocess.Popen" and _own(args[1]):
            here.due = True
            return
        if event == "_winapi.CreateProcess" and getattr(here, "due", False):       # Popen says it first and then goes through this one. What starts a process with no Popen - a multiprocessing child - comes here alone; the event's own words are not the command line (Python hands it broken), so the one let by is the one Popen named
            here.due = False
            return
        _say("start %s %s" % (event, args[1] if event == "subprocess.Popen" else sys._getframe(1).f_code.co_filename if event == "_winapi.CreateProcess" else args))
        raise Outside("a rig's release starts no process of the computer's")
    sys.addaudithook(started)

    def mine_alone(real):
        def ended(p):
            if p is not None and p not in procs.tree(procs.me()):
                if procs.alive([p]):
                    _say("end %s" % (p,))
                return not procs.alive([p])
            return real(p)
        return ended
    procs.end, procs.kill_tree = mine_alone(procs.end), mine_alone(procs.kill_tree)


def stand_in(serve):
    """The writes that are this computer's alone, each in its route's place saying it was reached."""
    import asker

    def standing(route, real):
        def make(h):
            if route == "/landing" and not isinstance(h.server, getattr(serve, "_SignInServer", ())):
                return real(h)
            _say("route %s" % route)
            return h._reply(json.dumps({"reached": route}).encode(), code=200)
        return make
    for route, w in list(serve.WRITES.items()):
        if w.askers == asker.THIS_COMPUTER:
            serve.WRITES[route] = w._replace(make=standing(route, w.make))


def as_it_is(*words):
    """The command line of serve.py with its own writes and its own starts, on a rig's hand data: the commit alone a hand one."""
    return [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import rig_release; rig_release.hand_commit(); import serve; serve.main()" % str(HERE), *[str(w) for w in words]]


def command(*words):
    """The command line of a release a rig starts."""
    return [sys.executable, str(HERE / "rig_release.py"), *[str(w) for w in words]]


def _selftest():
    import procs
    import scratch
    fails = []

    def check(name, ok, got=None):
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  got: %.600r" % (got,)), flush=True)
        if not ok:
            fails.append(name)
    td = Path(scratch.folder(prefix="orchard-rig-release-"))
    (td / "app").mkdir()
    (td / "app" / "launch.bat").write_bytes(b'@echo off\r\necho x > "%~dp0launched.txt"\r\nexit\r\n')    # the launcher of this root, should the real relaunch ever get so far
    env = dict(os.environ, ORCHARD_LOCAL=str(td / "local"), ORCHARD_STATE=str(td / "state"), ORCHARD_COMPUTER=str(td / "computer"), ORCHARD_DATA=str(td / "data"), PYTHONIOENCODING="utf-8")
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        probe = ("import sys; sys.path.insert(0, %r)\nimport rig_release as R\nR.shut()\nimport serve, procs, subprocess, multiprocessing\nout = []\n"
                 "for act in (serve._relaunch, lambda: procs.end(procs.of(%d)), lambda: procs.kill_tree(procs.of(%d)), multiprocessing.get_context('spawn').Process(target=print).start):\n"
                 "    try:\n        act(); out.append('went')\n    except Exception as ex:\n        out.append(type(ex).__name__)\n"
                 "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', 'serve.py', '--compute', '0']); procs.kill_tree(procs.of(p.pid)); p.wait(20)\n"
                 "R.stand_in(serve); import asker\nprint(out, sorted(r for r, w in serve.WRITES.items() if w.askers == asker.THIS_COMPUTER and w.make.__module__ != 'rig_release'))" % (str(HERE), other.pid, other.pid))
        p = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
        time.sleep(1.0)
        said = reached(td / "state")
        check("THE REAL RELAUNCH, CALLED IN A RIG'S RELEASE, STARTS NOTHING: it is refused where the process would start, and written down", any(s.startswith("start ") and "launch.bat" in s for s in said) and not (td / "app" / "launched.txt").exists() and "['Outside'" in p.stdout, (p.stdout, p.stderr[-400:], said))
        check("...and a child that Python starts with no Popen at all is refused and written down the same", any(s.startswith("start _winapi.CreateProcess ") and "multiprocessing" in s for s in said) and "'Outside'] " in p.stdout, (p.stdout, said))
        check("...a process not its own is not ended, and one of its own is", other.poll() is None and sum(s.startswith("end ") for s in said) == 2 and p.returncode == 0, (other.poll(), said, p.stderr[-400:]))
        check("...and every write that is this computer's alone has its stand-in", p.stdout.strip().endswith("[]"), p.stdout)
    finally:
        other.kill()
        other.wait(10)
    print("ALL PASS" if not fails else "%d FAILED" % len(fails), flush=True)
    return not fails


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(0 if _selftest() else 1)
    sys.argv = [str(HERE / "serve.py")] + sys.argv[1:]
    shut()
    import serve
    stand_in(serve)
    serve.main()
