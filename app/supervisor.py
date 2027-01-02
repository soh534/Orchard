# -*- coding: utf-8 -*-
"""THE SUPERVISOR (2026-09-26, after the follower failed silently - the fix is in the architecture, not in the follower):
the ONE process the machine starts at logon. Before it, every process on the desktop supervised
itself - the app server pulled the code (for the trader too) and restarted itself, the trader restarted itself, each had its own
Startup shortcut and reported only to its own console - so when one died, slept or never woke, its supervision and its reporting
died with it (a push of 2026-09-25 12:00 UTC never reached the live checkout and nothing said why).

Five duties, nothing else:

  code      every minute `git fetch` of the remote the machine follows (settings UPDATES_FROM; none: the code changes only when its owner
            changes it, and nothing here reaches a remote); when its main moved: the GATE, then a fast-forward of the live checkout, then app/provision.py.
            A pull that cannot fast-forward is left alone and recorded (a dirty tracked file is a person's to sort out).
  gate      the pushed commit checked out in a git worktree (.local/supervisor/gate) and every rig in GATE_RIGS proven there - no
            store, no state: those rigs are pure; one whose every read is as it was when it passed is read from keeping (library/rig_runs.py). Red = the live checkout stays where it is; recorded and notified; the same
            commit is not gated twice.
  children  the app server (serve.py --worker on 8770), the trader (trader.py --loop) and the session owner (gateway.py --own,
            where IBKR is configured), each restarted when it exits: at once
            when it exits 3 ("code changed - respawn me", said at the child's own safe moment: the server when no write is in
            flight, the trader between cycles), after 5 s on a crash, and after a 10-minute pause when it crashes four times in
            a minute (the pause ends early when a pull lands). A child never restarts itself. THE SUPERVISOR IS KEPT TOO (2026-09-29):
            launch.bat is a loop that starts it again when it exits 3 - which it does by itself when a landed pull changed
            app/supervisor.py, and when POST /restart is asked (the page's button, or curl); Ctrl-C and --stop
            leave the stop flag so the loop ends. Its children stop and start with it. Every child's output goes to a
            rolling log under .local/logs/. A server or trader started OUTSIDE the supervisor is never fought: the port or the
            process list says so, the status says "close it", and the child waits.
  status    http://<the machine's address>:8700/ (settings APP_ADDRESS: this computer only unless the machine's settings say otherwise) - a page; /status.json for the app and for the sessions; /log/<name>?n=200 for any log.
            The same status goes to .local/supervisor/status.json for the app server's /books.
  notify    a red gate, a child that keeps dying, a halted book, a fetch failing for an hour, a pull that cannot fast-forward:
            one email per event while it lasts (.local/supervisor/notify.json, filled once by --set-notify; absent = recorded,
            not sent - the status page says so).

The supervisor is born at a commit (its checkout's head at its start) and runs the files it loaded then: it goes back to the keeper (exit 3) only when a
file it loaded differs at the checkout's head from that commit; a landing that changes none of them leaves it alone, and the status says which loaded files changed.

  python app/supervisor.py --run               run: the real supervisor and its children (launch.bat's word); refused while another holds its port
  any other word, or none, is refused named, and nothing starts (MODES, read by library/modes.py)
  python app/supervisor.py --install-service   one Startup shortcut for launch.bat (one console for everything); the old trader/server shortcuts removed
  python app/supervisor.py --stop              end the running supervisor and everything under it
  python app/supervisor.py --set-notify        smtp host, port, user, password, to -> .local/supervisor/notify.json (never in git)
  python app/supervisor.py --selftest          the rigs: a constructed origin and live clone, fake children, the status server
  --run's options: --port N (status, default 8700)  --server-port N (the app server, default 8770)  --no-trader (a machine that serves but does not trade)
"""
import contextlib
import datetime
import ipaddress
import re
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))
import env                                               # where this process stands, and what it starts: the order of the machine's work (env.stand_as)
import fileio
import landing
import modes
import paths
import settings
import asker                                          # WHO ASKS (library/asker.py): the status server's door, the app's own
import brokers                                     # the broker's settings: whether this machine runs the gateway (brokers.gateway_here)
import suite as _suite
import rig_runs                                       # A RIG RUNS WHEN SOMETHING IT READ CHANGED (library/rig_runs.py): the kept passes, and the record of what a rig reads
import review                                         # THE DOOR'S RECORDS (app/review.py): pointers at the lines that open the door
import transcript_line                                # THE READING OF A LINE (library/transcript_line.py): who said it and the commit it names, for the door and the roles guard alike

LOCAL = paths.STATE                                   # the instance's state root (the rig points this at a temp dir)
HOME = Path.home()                                    # where the app keeps its own folders (~/.claude): the rig points this at a temp dir
PORT = paths.SUPERVISOR_PORT                          # the status page, and the door's /review (8771-8774 are the app server's compute children - never those)
SERVER_PORT = 8770                                    # the user's port: it belongs to whichever version is fit to answer (app/landing.py)
QUEUE = "queue/"                                      # THE MERGE QUEUE: origin's queue/<name> branches, landed one at a time, the oldest first (Code._from_queue)
JUDGE_PORT = 8760                                     # THE OLD CODE'S JUDGE: the version answering, started again beside a warm in the background on its own ports, so the comparison never asks the user's server (2026-11-06)
FETCH_EVERY = 60.0
STANDS_LIMIT = 600                                  # seconds a code has to say whether its world stands
SAID_EVERY = 5.0                                    # seconds between what a person reads of a candidate's world being read or made, whether it says a line or not
CRASH_WAIT = 5.0
STORM_N, STORM_WINDOW, STORM_PAUSE = 4, 60.0, 600.0
FETCH_FAILING_AFTER = 3600.0
RELOAD_EXIT = 3                                       # a child's "code changed - respawn me" (serve.py's _RELOAD_EXIT, the trader's exit between cycles)
HALT_EXIT = 4                                         # the supervisor's start stopped (its provision), why said on its console: the keeper (launch.bat) waits for the person instead of starting it again
ENDED_BY_WINDOWS = 0x40010004                         # the exit code Windows gives a process it ends while shutting down (2026-11-06, a restart for an update: every child's end at 19:08:34 was logged a crash)
GATE_SUITE = "app/suite.py --run --port 8805"        # THE UI SUITE IN THE GATE (2026-09-26): headless, against a proving instance of the pushed code - the machine's data as of the frozen world's moment (2026-10-31), its own state under the worktree
GATE_RIGS = ("app/tripwire.py", "app/backup.py --selftest", "app/size_rig.py", "app/day_rig.py", "app/cold_rig.py", "library/audit_data.py --selftest", "app/landing.py --selftest", "app/maker.py --selftest", "library/subjects.py --selftest", "library/groups.py", "library/group_facts.py", "library/facts.py", "library/lineage.py", "library/mix.py", "library/mixbook.py", "library/exchange_time.py", "library/books.py", "library/ledger.py", "library/brokers/sim.py", "library/brokers/ibkr.py", "library/brokers/session.py", "app/gateway.py --selftest", "library/indicators.py", "library/swings.py", "library/timeline.py", "library/trades.py", "library/matcher.py", "library/simulate.py", "library/stepwise.py", "library/execution.py", "library/engine_chart.py", "library/candles.py --test", "library/reconcile.py", "library/account.py",
             "app/trader.py --selftest", "app/serve.py --selftest", "app/refresh.py --selftest", "app/suite.py --selftest", "app/supervisor.py --selftest", "library/rules.py --selftest", "library/saved_strategies.py", "library/lines.py", "library/candle_strategy.py", "library/rule_strategy.py", "library/basket_strategy.py", "library/board.py", "library/holding.py", "library/signal_strategy.py", "library/fileio.py", "library/memo.py", "library/derivations.py", "app/proving.py --selftest", "library/ring.py", "library/watchlist.py", "library/portfolio.py", "library/procs.py", "library/scratch.py", "library/releases.py", "library/sec.py", "library/settings.py", "app/public_rig.py", "library/strategy.py --selftest", "library/profiles.py", "library/comove.py", "library/keeper.py",
             "library/env.py", "library/tables.py", "library/factstore.py", "library/reference.py", "library/identity.py --selftest", "library/index_list.py --selftest", "library/sp500_universe.py --selftest", "library/ingest.py --selftest", "library/fundq.py", "library/candle_store.py", "library/world.py --selftest", "library/dataset_query.py --selftest", "library/selection.py", "library/candles_archive.py", "library/kept.py", "library/group_line.py", "library/events.py", "library/said.py", "library/modes.py", "library/rounds.py", "library/polygon_fetch.py", "app/review.py --selftest", "app/machine_page.py --selftest", "app/moment_rig.py --routes", "library/supervisor_doing.py", "app/research.py --selftest",
             "library/breadth.py", "library/rank.py", "library/answered.py", "library/asking.py", "library/sign_in.py --selftest", "app/rig_release.py --selftest", "app/sign_in_rig.py", "library/costs.py", "library/picks.py", "library/tape.py", "app/provision.py --selftest",
             "library/asker.py --selftest", "app/asker_rig.py", "library/let_in.py", "library/transcript_line.py", "library/rig_runs.py")
_VENV = ROOT / ".venv" / "Scripts" / "python.exe"
PY = str(_VENV) if _VENV.exists() else sys.executable
MODES = {                                             # THE SUPERVISOR RUNS ONLY WHEN ASKED TO RUN: every word it knows; the real run is --run, never the absence of a word
    "--run": {"--port": int, "--server-port": int, "--no-trader": None},
    "--selftest": {},
    "--gate-list": {},                                # what this commit's gate runs (the running supervisor asks it of the commit under test)
    "--gate-rigs": {"<worktree>": str},               # a builder's proof before its push: the worktree's gate list run exactly as the gate runs it, on one hand state, nothing left (gate_rigs)
    "--wait-alert": {"--from": int},
    "--set-notify": {},
    "--follow": {},                                  # the running supervisor's stream on this console
    "--stop": {},
    "--install-service": {},
}


PROVES_LINE = re.compile(r"^Proves:[ \t]*(.*?)[ \t]*$", re.M)


def proves(bodies):
    """THE STEPS A CHANGE PROVES (2026-10-31: a push proves the steps its change touches): each commit's message names the
    suite steps it touches in a line `Proves: <a part of a step's name> || <another>`, or `Proves: none` (rigs only); `Proves: all` goes to
    the nightly (gate_suite refuses it). Over the commits' messages: None when no commit says (the gate refuses to guess), "all" when any
    says all, else the parts joined by || (each once, in order) - "" when every line says none."""
    parts, said = [], False
    for body in bodies:
        for m in PROVES_LINE.finditer(body or ""):
            said = True
            for x in m.group(1).split("||"):
                x = x.strip()
                if x.lower() == "all":
                    return "all"
                if x and x.lower() != "none" and x not in parts:
                    parts.append(x)
    return " || ".join(parts) if said else None


PROVES_ALL_REFUSED = "'Proves: all' goes to the nightly: a push names the steps it touches in a line 'Proves: <a part of a step's name> || ...', or 'Proves: none' (rigs only)"
GATE_NIGHTLY = ("app/moment_rig.py",)                                                 # THE INSTANCE'S MOMENT BOUNDS EVERY READ: beside the whole suite, once per frozen moment, the harness standing two instances (minutes); its route table against its recipes runs in GATE_RIGS (--routes, seconds)
NIGHTLY_CAP = 3600                                    # seconds a nightly harness may take before its process tree is ended (it stands two instances and asks every route)
GATE_BY_HAND = {                                      # A RIG NO LIST RUNS UNATTENDED, AND WHY: run by a person who has read the reason
    "app/ring_capture.py --selftest": "records the screen: every check it holds grabs the Orchard window (the primary screen when none is open) with ffmpeg",
    "library/dataset_reader.py": "reads the machine's dataset: a smoke of the research reader on the real dataset, never on a hand root",
}
_HOLDS_RIG = re.compile(r"""^def _?selftest\(|['"]--(?:selftest|test)['"]""", re.M)
_SAYS_FAIL = re.compile(r"""['"]\s*FAIL\b""")


def rigs_held(root):
    """THE RIGS THE CODE HOLDS, read from the files themselves: every .py under paths.CODE_FOLDERS (the product's code) named *_rig.py, defining a selftest, taking a
    --selftest / --test word, or whose __main__ block says FAIL - as paths from the root."""
    out = set()
    for d in paths.CODE_FOLDERS:
        for p in sorted((Path(root) / d).rglob("*.py")):
            s = p.read_text(encoding="utf-8", errors="replace")
            main = s.split('if __name__ == "__main__":', 1)
            if p.name.endswith("_rig.py") or _HOLDS_RIG.search(s) or (len(main) == 2 and _SAYS_FAIL.search(main[1])):
                out.add(p.relative_to(root).as_posix())
    return out


def rigs_unplaced(root, lists):
    """EVERY RIG IS ON ONE LIST: {file or command: what is wrong} - a file that holds a rig and no list names, a command two lists (or one
    twice) name, and a file named that holds no rig; empty when each rig is named exactly once (a file of two words, moment_rig's, is two
    rigs)."""
    asked = {}
    for ls in lists:
        for cmd in ls:
            asked[" ".join(cmd.split())] = asked.get(" ".join(cmd.split()), 0) + 1
    named = {c.split()[0] for c in asked}
    held = rigs_held(root)
    out = {f: "holds a rig no list names" for f in held if f not in named}
    out.update({c: "named %d times" % n for c, n in asked.items() if n > 1})
    out.update({f: "named, holds no rig" for f in named if f not in held})
    return out


SUITE_GRACE = 120                                     # seconds past the suite's own cap before its process tree is ended: the suite says it ran out itself, with the steps it logged


def gate_suite(said, length):
    """THE SUITE A PUSH ASKS OF THE GATE (2026-11-04, the gate judged by its own clock): from its commits' lines (proves) and the suite's measured
    length, the arguments after the commit's suite command and its cap in seconds; None for rigs only. The whole suite runs once per frozen
    moment on the nightly, so a line naming all is refused here, and a push naming no steps at all is refused as it always was."""
    if said is None:
        raise RuntimeError("the commits name no suite steps they prove: a line 'Proves: <a part of a step's name> || ...' or 'Proves: none' in a commit's message")
    if said == "all":
        raise RuntimeError(PROVES_ALL_REFUSED)
    if not said:
        return None
    cap = _suite.suite_cap(length)
    return ["--only", said, "--timeout", str(cap)], cap


def suite_length(text, secs, kept):
    """The suite's measured length after a nightly run: its seconds when it finished (it said its RESULT), else the length kept before - a run
    ended at its cap measured a limit, never the suite."""
    return round(secs, 1) if any(ln.startswith("RESULT") for ln in text.splitlines()) else kept


def command_said(name, ran):
    """WHAT A NIGHTLY COMMAND SAID OF ITS VERDICT, under its name - one rule for the suite and every harness: its FAIL and RESULT lines; a red one
    that said no FAIL of its own (it died, or was ended at its cap) said why in its last lines - a traceback's frames and its error - so
    those are carried, and beside them the line saying it was ended."""
    own = [ln for ln in ((ran.stdout or "") + "\n" + (ran.stderr or "")).splitlines() if ln.strip() and ln != ran.ended]
    if ran.returncode != 0 and not any(ln.startswith("FAIL") for ln in own):
        lines = own[-25:]
    else:
        lines = [ln for ln in own if ln.startswith(("FAIL", "RESULT"))][-25:]
    return ["%s: %s" % (name, ln) for ln in lines + ([ran.ended] if ran.ended else [])]


def sup_dir():
    return LOCAL / "supervisor"


def kept_read(path, empty, log):
    """A FACT THE SUPERVISOR KEEPS ACROSS ITS OWN RESTARTS (2026-10-03, the trader's lesson: nothing that changes what a process does
    lives only in its memory) - read from its file in the supervisor's folder; no file yet = `empty`. An unreadable file is moved
    aside and said: what it held (an alert popped, a verdict, a crash count) is only asked again, never acted on wrongly."""
    path = Path(path)
    if not path.exists():
        return empty
    try:
        return fileio.read_json(path)
    except Exception as ex:
        os.replace(path, path.with_suffix(path.suffix + ".bad"))
        log.write("supervisor: %s could not be read (%s) - moved aside, started empty" % (path.name, ex))
        return empty


def kept_write(path, obj):
    """The kept fact written whole (a temp file replaced), so a restart never reads half of it."""
    fileio.write_json(path, obj)


def logs_dir():
    return LOCAL / "logs"


def a_port():
    """A port the system gives: a release's own (2026-11-10, item 11: as many releases run at once as pages need, so no pair of ports is theirs)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def now_s():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log_files():
    """Every log the status page can show: the supervisor's captures and the two the processes write themselves."""
    d = {n: logs_dir() / (n + ".log") for n in ("supervisor", "server", "refresh", "trader", "gate", "provision", "capture")}
    d["gateway"] = logs_dir() / "gateway.log"            # the session owner's narration (app/gateway.py --own, the supervisor's child)
    d["gateway-java"] = LOCAL / "ibkr" / "gateway-java.log"   # the Java's console, written by the owner
    d["trader-own"] = LOCAL / "state" / "trader.log"
    own = sorted((LOCAL / "ibkr" / "clientportal.gw").rglob("*.log"), key=lambda p: p.stat().st_mtime) if (LOCAL / "ibkr" / "clientportal.gw").exists() else []
    if own:
        d["gateway-own"] = own[-1]                        # THE GATEWAY'S OWN LOG (2026-09-29): the Client Portal Gateway's newest log file - the only place that says why a session ended
    return d


# ---- logs -------------------------------------------------------------------------------------------------------------------
_SUBS = []                                            # THE NARRATION (2026-09-29): every log line, the moment it is written, to whoever subscribed (GET /stream) - nobody polls to learn what is happening
_SUBS_LOCK = threading.Lock()


def subscribe():
    import queue
    q = queue.Queue(maxsize=2000)
    with _SUBS_LOCK:
        _SUBS.append(q)
    return q


def unsubscribe(q):
    with _SUBS_LOCK:
        if q in _SUBS:
            _SUBS.remove(q)


def _publish(name, line):
    with _SUBS_LOCK:
        subs = list(_SUBS)
    for q in subs:
        try:
            q.put_nowait((name, line))
        except Exception:
            pass                                       # a subscriber that stopped reading loses lines, never blocks the writer


class Log:
    """A rolling log file under .local/logs/: every line stamped, rolled at 5 MB with one previous kept - and published (subscribe())."""
    LIMIT = fileio.ROLL_AT

    def __init__(self, name):
        self.name = name
        self.lock = threading.Lock()

    @property
    def path(self):
        return logs_dir() / (self.name + ".log")

    def write(self, line):
        with self.lock:
            try:
                stamped = now_s() + " " + str(line).rstrip("\r\n")
                fileio.append_line(self.path, stamped, self.LIMIT)
                _publish(self.name, stamped)
            except Exception:
                pass


def tail(path, n):
    """The last n lines of a file (from at most its last 512 KB); [] when it does not exist."""
    p = Path(path)
    if not p.exists():
        return []
    try:
        with fileio.open_read(p) as h:
            h.seek(0, 2)
            size = h.tell()
            h.seek(max(0, size - 524288))
            data = h.read()
        lines = data.decode("utf-8", "replace").splitlines()
        if size > 524288 and lines:
            lines = lines[1:]
        return lines[-n:] if n > 0 else lines
    except Exception as ex:
        return ["(unreadable: %s)" % ex]


# ---- processes ----------------------------------------------------------------------------------------------------------------
sys.path.insert(0, str(HERE))
import procs                                    # one definition (library/procs.py, the machine's process facts): a process is its pid and its moment


def port_answers(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except OSError:
        return False


class _Found:
    """A process this supervisor did not start, standing where a Popen stands: the server kept across the supervisor's own restart."""

    def __init__(self, proc):
        self.proc, self.pid = proc, proc.pid
        self.returncode = None

    def poll(self):
        if procs.running(self.proc):
            return None
        self.returncode = -1
        return self.returncode

    def terminate(self):
        procs.end(self.proc)                          # only while it is the process found

    kill = terminate

    def wait(self, timeout=None):
        t0 = time.time()
        while self.poll() is None:
            if timeout is not None and time.time() - t0 > timeout:
                raise TimeoutError("pid %d still alive" % self.pid)
            time.sleep(0.1)
        return self.returncode


class Child:
    """One supervised process: its spec, its log, its restart discipline. `blocked` (optional) answers why the child must NOT
    start right now - a foreign process holding its place - and the child waits, saying so, until that clears."""

    def __init__(self, name, argv, cwd, env=None, blocked=None, probe=None, probe_every=60.0, probe_misses=5, own_log=False, on_start=None, grant=()):
        self.grant = tuple(sorted(grant))             # WHAT THIS DUTY MAY WRITE BEYOND ITS OWN RECORD (paths.GRANT_WORDS), named here where the duty is named: handed in its environment alone (named)
        if not set(self.grant) <= set(paths.GRANT_WORDS):
            raise ValueError("a duty's grant is words of %s: %r" % (", ".join(paths.GRANT_WORDS), self.grant))
        self.own_log = own_log                        # it writes its own log (ORCHARD_LOG): nothing of this supervisor stands between it and the file, so it outlives this supervisor's restart
        self.on_start = on_start
        self.name = name
        self.argv = [str(a) for a in argv]
        self.cwd = str(cwd)
        self.env = dict(env or {})
        self.blocked = blocked
        self.probe = probe                            # THE LIVENESS LADDER (2026-09-28): a callable that says whether the running child answers; asked every probe_every seconds,
        self.probe_every = probe_every                # and only probe_misses misses IN A ROW restart it (a process that is alive but silent for minutes - the gateway hung after
        self.probe_misses = probe_misses              # IBKR's weekend reset). One miss is never a verdict: the old gateway check killed a healthy newborn on a slow answer
        self.misses = 0
        self.probed_at = 0.0
        self.probe_kill = False
        self.log = Log(name)
        self.p = None
        self.pid = None
        self.started = None
        self.kept = sup_dir() / ("crashes_%s.json" % name)    # KEPT ACROSS THE SUPERVISOR'S RESTARTS (2026-10-03): the recent crashes and the pause
        k = kept_read(self.kept, {}, self.log)
        self.exits = [float(x) for x in k.get("exits", [])]   # times of the recent crashes (the storm counter)
        self.restarts = 0
        self.last = None                              # the last exit: {code, at, after_s, kind}
        self.paused_until = float(k.get("paused_until", 0.0))
        self.next_start = 0.0
        self.block_reason = None

    def alive(self):
        return self.p is not None and self.p.poll() is None

    def environ(self):
        """The environment this child is started with: the one start builds, and the one the rig starts a stand-in with."""
        kid_env = dict(os.environ, ORCHARD_PRIORITY=env.BACKGROUND)       # a child stands where this supervisor names it: the machine's own work unless named otherwise (env.stand_as)
        kid_env.update(self.env)
        kid_env.setdefault("PYTHONIOENCODING", "utf-8")
        return named(kid_env, self.grant)

    def start(self):
        kid_env = self.environ()
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)   # no console of its own (a console child of a windowless parent would get a fresh window, 2026-09-27)
        if self.own_log:
            logs_dir().mkdir(parents=True, exist_ok=True)
            with open(logs_dir() / (self.name + ".crash.log"), "ab") as out:     # what it says before its own log is open, or dying natively
                self.p = subprocess.Popen(self.argv, cwd=self.cwd, env=kid_env, stdout=out, stderr=subprocess.STDOUT, creationflags=flags)
        else:
            self.p = subprocess.Popen(self.argv, cwd=self.cwd, env=kid_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
            threading.Thread(target=self._pump, args=(self.p,), daemon=True).start()
        self.pid = self.p.pid
        self.started = time.time()
        self.block_reason = None
        self.log.write("supervisor: started pid %d: %s" % (self.p.pid, " ".join(self.argv)))
        if self.on_start is not None:
            self.on_start(self)

    def found(self, proc):
        """This child is the process already running as `proc` (procs.Proc: its pid and its moment)."""
        self.p = _Found(proc)
        self.pid = proc.pid
        self.started = time.time()
        self.log.write("supervisor: found pid %d still answering: %s" % (proc.pid, " ".join(self.argv)))

    def _pump(self, p):
        for raw in iter(p.stdout.readline, b""):
            self.log.write(raw.decode("utf-8", "replace"))

    def stop(self):
        if self.alive():
            try:
                self.p.terminate()
                self.p.wait(timeout=10)
            except Exception:
                try:
                    self.p.kill()
                except Exception:
                    pass
        self.log.write("supervisor: stopped")

    def resume(self):
        """A pull landed: a paused child (a crash storm) is tried again now - the code may be what changed."""
        if self.paused_until > time.time():
            self.paused_until = 0.0
            self.next_start = 0.0
            kept_write(self.kept, {"exits": self.exits, "paused_until": self.paused_until})
            self.log.write("supervisor: the pause ends early - a pull landed")

    def tick(self, slog):
        """Start, restart or wait. The restart discipline lives here and nowhere else."""
        now = time.time()
        if self.alive():
            if self.probe and now - self.started > self.probe_every and now - self.probed_at >= self.probe_every:
                self.probed_at = now
                ok = False
                try:
                    ok = bool(self.probe())
                except Exception:
                    ok = False
                self.misses = 0 if ok else self.misses + 1
                if self.misses >= self.probe_misses:
                    line = "%s has not answered %d probes over %.0f s - restarting it" % (self.name, self.misses, self.misses * self.probe_every)
                    self.log.write("supervisor: " + line); slog.write(line)
                    self.probe_kill = True
                    self.stop()
            return
        if self.p is not None:                        # an exit not yet handled
            code = self.p.returncode
            after = now - (self.started or now)
            self.p = None
            self.exits = [t for t in self.exits if now - t < STORM_WINDOW]
            if self.probe_kill:                       # our own restart after the probes: not a crash, not a storm
                kind = "not answering"
                self.probe_kill = False; self.misses = 0
                self.next_start = now + CRASH_WAIT
            elif code == RELOAD_EXIT:
                kind = "code changed"
                self.next_start = now
            elif code == ENDED_BY_WINDOWS:                # Windows shutting down ended it: no crash, no storm
                kind = "ended by Windows shutting down"
                self.next_start = now + CRASH_WAIT
            else:
                kind = "crash" if code != 0 else "exit"
                self.exits.append(now)
                if len(self.exits) >= STORM_N:
                    kind = "crash storm"
                    self.paused_until = now + STORM_PAUSE
                self.next_start = now + CRASH_WAIT
            self.restarts += 1
            self.last = {"code": code, "at": now_s(), "after_s": round(after, 1), "kind": kind}
            kept_write(self.kept, {"exits": self.exits, "paused_until": self.paused_until})
            line = "%s exit code=%s after %.1fs (%s)" % (self.name, code, after, kind)
            self.log.write("supervisor: " + line)
            slog.write(line + (" - paused %d s" % STORM_PAUSE if kind == "crash storm" else ""))
        if now < self.paused_until or now < self.next_start:
            return
        reason = self.blocked() if self.blocked else None
        if reason:
            if reason != self.block_reason:
                self.block_reason = reason
                self.log.write("supervisor: not started - " + reason)
                slog.write("%s not started - %s" % (self.name, reason))
            return
        self.start()

    def status(self):
        now = time.time()
        return {"name": self.name, "pid": self.pid if self.alive() else None, "alive": self.alive(),
                "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)) if self.started else None,
                "uptime_s": round(now - self.started) if self.alive() and self.started else None,
                "restarts": self.restarts, "last_exit": self.last,
                "paused_s": round(self.paused_until - now) if self.paused_until > now else 0,
                "blocked": self.block_reason if not self.alive() else None, "argv": self.argv,
                "probe_misses": self.misses if self.probe else None}


def trader_round():
    """THE TRADER'S ROUND MARKER (2026-09-29): what the loop last did and when, with its age and whether it is silent - read by its one reader
    (rounds.trader_marker, the Books pane's too), under this instance's state; None when there is none. A loop in sync is silent in its log -
    this is how that differs from a loop that is stuck."""
    import rounds
    return rounds.trader_marker(LOCAL)


def trader_fresh():
    """The trader child's liveness probe: its marker is younger than rounds.SILENT_ROUNDS rounds."""
    d = trader_round()
    return bool(d) and not d["stale"]


def trader_phrase(d):
    if not d:
        return "trader: no round yet"
    words = ", ".join("%s %s" % (k, v) for k, v in sorted((d.get("books") or {}).items()) if not str(k).endswith(":sync") or v) or "nothing to say"
    return "%s round %s %ds ago (%s%s: %s)" % ("TRADER SILENT:" if d.get("stale") else "trader", d.get("phase"), d["age_s"], d.get("t") or "-", " pid %s" % d.get("pid"), words)


def trader_loops():
    """Every process on this machine running `trader.py --loop`, by pid (the process list, not a pid file: a loop started by hand
    or by the old Startup shortcut counts too)."""
    return [p.pid for p in procs.every() if Path(procs.program(p) or "").name.lower().startswith("python") and re.search(r"trader\.py.*--loop", procs.command(p) or "", re.I | re.S)]


def foreign_trader(live, loops=trader_loops):
    """A trader loop the supervisor did not start, still alive: ours waits (two loops would trade the same books twice). Whether one runs is NOT
    KNOWN while the machine's processes cannot be read: ours waits on that too, asked again at the next tick."""
    try:
        pids = loops()
    except OSError as ex:
        return "whether another trader loop runs cannot be told: %s" % ex
    if pids:
        return "a trader loop the supervisor did not start is running (pid %s) - close it" % ", ".join(str(p) for p in pids)
    return None


def session_fresh(live):
    """The gateway child's liveness probe: the session owner writes its fact every check - a fact older than its staleness is a silent owner."""
    sys.path.insert(0, str(Path(live) / "library"))
    from brokers import session as S
    return S.fresh(S.read())


def foreign_owner(live, fact=None):
    """ANOTHER GATEWAY OWNER, running as itself (the session fact's owner, said with its moment - session.other_owner, the one
    definition): ours waits, said, until it ends - a second owner would log in and tickle beside it. None when there is none. `fact`:
    the rig's record; the machine's fact otherwise."""
    sys.path.insert(0, str(Path(live) / "library"))
    from brokers import session as S
    other = S.other_owner(S.read() if fact is None else fact)
    return S.owner_words(other) if other is not None else None


def gateway_child(live):
    """THE GATEWAY CHILD IS THE SESSION OWNER (2026-09-29): app/gateway.py --own runs IBKR's Client Portal Gateway and owns its
    session - the login, the keep-alive, the fact every reader reads (library/brokers/session.py). The Java is the owner's child
    with its console in a file, so it outlives the owner, and the owner that comes next adopts what answers on the port: a supervisor
    restart costs no login. Not started while another owner runs (foreign_owner) - waiting, said, never a crash. The probe is the
    fact's age; nothing here touches the port. None where the paper account's login is not given (brokers.gateway_here: the settings
    of the live checkout's .env, or of this supervisor's environment) - given in part, the owner runs and its login says what is missing."""
    if not brokers.gateway_here(root=live):
        return None
    app = Path(live) / "app"
    return Child("gateway", [PY, app / "gateway.py", "--own"], cwd=live, blocked=lambda: foreign_owner(live), probe=lambda: session_fresh(live), probe_every=60.0, probe_misses=5, grant=(paths.BOOKS_KIND,))


def handed(live):
    """THE MACHINE'S SETTINGS AS A CHILD IS HANDED THEM: every line of the live checkout's .env (settings.held: the file whole, since what this
    supervisor starts may be newer than it and read a setting it has no name for) that this supervisor's own environment does not give - so a
    child reads each name as its starter does (settings.get: the environment first, else the file). Its starter lays what it names for the
    child (its standing, its grant, its ORCHARD_ words) over these, so no line of the file replaces them; and an ORCHARD_ word is a starter's
    word to its child, read from the environment alone (env, paths) and never a setting (settings.get refuses it), so a line in that namespace is
    handed to no child: a word the supervisor neither holds nor names (a clock pinned, a state moved) cannot reach a release from the file."""
    return {k: v for k, v in settings.held(Path(live) / ".env").items() if not k.upper().startswith("ORCHARD_") and not (os.environ.get(k) or "").strip()}


LANDING_WORDS = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "ORCHARD_PRIORITY": env.BACKGROUND}


def landing_env(**given):
    """THE LANDING'S OWN WORK STANDS IN THE BACKGROUND (env.stand_as): the environment of a gate's rigs and suite, the nightly suite and a warm - named no
    grant (named): this process's own environment never holds one, and what it starts holds only the one its duty is named."""
    return named(dict(os.environ, **dict(given, **LANDING_WORDS)), ())   # its own words laid over what it is given: a settings line among them cannot replace them


def rig_env(wt):
    """A GATE'S RIG'S ENVIRONMENT: the machine's own (rig_runs.machine_env: no word of the shell that started this process, so a builder's rig and the gate's stand
    on one), no setting of the machine's, the landing's words, named no grant and nothing of this supervisor's own places, its data root, the saved work and the
    computer's home made of the gate's hand state (rig_runs.hand_state)."""
    st = rig_runs.hand_state(wt)
    base = {k: v for k, v in settings.without(rig_runs.machine_env()).items() if not k.startswith("ORCHARD_")}
    return named(dict(base, **LANDING_WORDS, ORCHARD_LOCAL=str(st / "local"), ORCHARD_DATA=str(st / "data"), ORCHARD_COMPUTER=str(st / "computer")), ())


def rig_table():
    """Where this supervisor's gate keeps its rigs' passes: in its own state - the folder a builder finds from its worktree (rig_runs.machine_table)."""
    return sup_dir() / "rigs"


def gate_runs(wt, cmds, suite, kid_env, write, name, table=None, every=False):
    """THE GATE'S RUN OF ITS LIST, ONE DEFINITION (the gate's, a builder's before its push: --gate-rigs, and the nightly's): each rig in its order on the
    one hand state kid_env names (rig_env), read from `table` while everything it read still says what it said and run otherwise (rig_runs), stopped at the
    first red unless `every` is asked; then what any of them left there (rig_runs.left) is red, named; then the suite steps. No table: each runs from nothing and nothing is kept.
    -> {ok, tail, rigs: how many passed or ran, kept: how many of them were read from keeping}, and with `every` red: {rig: its run}."""
    res = {"ok": True, "tail": [], "rigs": 0, "kept": 0}
    runner, red = rig_runs.Runner(wt, kid_env, table), {}
    total = len(cmds) + len(suite)
    for k_, cmd in enumerate(cmds + [None] + suite):
        if cmd is None:                        # A RIG IS A PROOF ON HAND-MADE THINGS: every rig has run on the gate's one hand state - what any of them left there, or in the worktree's own .local (a child that fell back to the checkout's), is red here
            left = rig_runs.left(wt)
            if left:
                res["ok"] = False
                res["tail"] = ["the rigs left %d file(s) in the state they stood on - a rig keeps its hand-made things in its own folder and leaves nothing: %s" % (len(left), "; ".join(left[:20]))]
                for ln in res["tail"]:
                    write("  " + ln)
                break
            continue
        of = "%s: rig %d/%d" % (name, (k_ + 1 if k_ < len(cmds) else k_), total)
        if isinstance(cmd, tuple):
            label, cmd, cenv, tmo = cmd
            write("%s %s" % (of, label))       # said as it starts: whoever follows the stream sees the wait move
            t1 = time.time()
            r, why = rig_runs.run([str(a) for a in cmd], str(wt), cenv, tmo), None   # a command past its timeout is ended with its whole process tree (the suite's servers included) and counted red
        else:
            cmd = [str(a) for a in cmd]
            rig = " ".join(cmd[1:])
            label = (Path(cmd[0]).name + " " + rig)[:120]
            kept = runner.kept(rig, cmd)
            if kept is not None:
                write("%s %s: nothing it read has changed since it passed at %s (%.0fs)" % (of, rig, kept["at"], kept["secs"]))
                res["rigs"] += 1
                res["kept"] += 1
                continue
            write("%s %s" % (of, rig))
            t1 = time.time()
            r, why = runner.run(rig, cmd, 900)
        text = (r.stdout or "") + (r.stderr or "")
        write("%s -> exit %d (%.0fs)%s" % (label, r.returncode, time.time() - t1, " - not kept: %s" % why if why else ""))
        if label == "suite":
            for ln in text.splitlines()[-3:]:
                write("  " + ln)
        res["rigs"] += 1
        if r.returncode != 0:
            res["ok"] = False
            res["tail"] = ["%s -> exit %d" % (label, r.returncode)] + [ln for ln in text.splitlines() if not ln.startswith("PASS ")][-25:]
            for ln in res["tail"]:
                write("  " + ln)
            if not every:
                break
            red[rig] = r
    return dict(res, red=red) if every else res


def nightly_rigs(wt, rigs, write, name):
    """THE NIGHTLY RUNS EVERY RIG FROM NOTHING: the commit's whole list, each whatever another said, reading no kept pass and keeping none, so a pass that stands for
    what is no longer true shows within a day -> ([(rig, its run)] of the red ones, the lines to say). Where a kept pass of a red rig still holds it is withdrawn, and said."""
    kid_env, cmds = rig_env(wt), {rig: [PY, *rig.split()] for rig in rigs}
    res = gate_runs(wt, list(cmds.values()), [], kid_env, write, name, every=True)
    runner, kept, said = rig_runs.Runner(wt, kid_env), rig_runs.Table(rig_table()), []
    for rig in res["red"]:
        at = runner.withdrawn(rig, cmds[rig], kept)
        if at:
            said.append("%s: red here, though a pass of it kept at %s still held: what turned it red is nothing the record of its reads holds (the clock, the machine) - the pass is withdrawn, and the next gate runs it" % (rig, at))
    if not res["ok"] and not res["red"]:
        said += res["tail"]                                        # what the rigs left where they stood: a red of the list, no one rig's
    return list(res["red"].items()), said, res["ok"]


def gate_rigs(wt):
    """A BUILDER PROVES "NOTHING LEFT" AS THE GATE DOES (supervisor.py --gate-rigs <worktree>): the worktree's own gate list, read and run exactly as
    the gate runs it (gate_runs on rig_env, the suite aside - a builder runs its suite steps itself), on a fresh hand state inside it, its passes read from and kept
    in the machine's one table - what runs here the gate reads. -> the verdict."""
    wt = Path(wt).resolve()
    shutil.rmtree(rig_runs.hand_state(wt), ignore_errors=True)
    kid_env = rig_env(wt)
    gl = subprocess.run([PY, "app/supervisor.py", "--gate-list"], cwd=str(wt), capture_output=True, text=True, timeout=120, env=kid_env, encoding="utf-8", errors="replace")
    declared = json.loads(gl.stdout) if gl.returncode == 0 else None
    if not declared or not declared.get("rigs"):
        return {"ok": False, "tail": ["the worktree's gate list could not be read: %s" % ((gl.stderr or gl.stdout or "").strip()[-300:] or "exit %d" % gl.returncode)], "rigs": 0}
    t0 = time.time()
    other = rig_runs.not_as_laid(wt)
    if other:
        print("%d file(s) here hold other line endings than a checkout lays, so the gate runs the rigs that read them again (commit, remove them, git checkout -- them): %s" % (len(other), ", ".join(other)), flush=True)
    res = gate_runs(wt, [[PY, *rig.split()] for rig in declared["rigs"]], [], kid_env, lambda ln: print(ln, flush=True), Path(wt).name, rig_runs.machine_table(wt))
    res["secs"] = round(time.time() - t0, 1)
    return res


def switch_said(sha, was, said):
    """WHAT A RELEASE SWITCH IS, derived from its two commits: None for a landing (another commit answers); for the same commit answering again, the
    release replaced to hold its grant, in words - the words the one it replaced said it held and the words named."""
    if sha != was:
        return None
    return "the release on %s replaced to hold its grant: it said %s, the supervisor names %s - no commit came" % (sha[:7], "none" if not said else ", ".join(said), ", ".join(sorted(SERVER_GRANT)))


def fill_judged(saw, after):
    """THE ONE RULE OF A CANDIDATE'S PASS: WAIT OR HOLD, derived from what the pass saw (refresh.fill's last line) and the supervisor's own read of its
    world after it (--stands) -> (True, None) its world stands; (False, words) a wait; (None, words) a hold. A HOLD NEEDS EVIDENCE OF THE
    CANDIDATE'S OWN FAULT: its pass's own process ended without saying what it saw, or - nothing it read having moved from its start to the read
    after it (world.read_now, equal) - it raised, or its own read at its end did not stand. A location it read behind its writer, anything it read
    moving while it ran, a read after it that did not say (_stands: None), or a world that stood at its own read and not at the read after (same code, same world, two moments: what it reads or the
    clock moved) is a wait: the same pass on settled inputs is the next look's."""
    if after.get("stands"):
        return True, None
    if saw.get("ended"):
        return None, saw["ended"]
    if saw.get("behind"):
        return False, "its own pass waits: %s" % saw["behind"]
    if after.get("stands", False) is None:
        return False, "whether its world stands after its own pass is not known: %s" % after.get("why")
    if saw.get("read") is None or saw.get("read") != after.get("read"):
        return False, "what its pass read moved while it ran, so its world does not stand yet (%s): it is made again" % after.get("why")
    if saw.get("stands"):
        return False, "its world stood at its pass's own read and not at the read after (%s): what it reads or the clock moved between - it is made again" % after.get("why")
    return None, "it does not stand after its own pass on what did not move: %s" % (saw.get("error") or saw.get("why") or after.get("why") or "it said nothing")


def stands_said(st):
    """What a code said of its world (Versions._stands), in words: it stands, it does not, or that is not known."""
    return "stands" if st.get("stands") else "%s (%s)" % ("is not known to stand" if st.get("stands", False) is None else "does not stand", st.get("why"))


def fill_said(work, secs, now=None):
    """WHAT A PERSON READS OF A FILL UNDER WAY, from its pass's own work under way (refresh's work.json, the work alone - never the data's
    facts): how long it has run, then every piece in the list's one order, each by one rule (piece_said) - no file yet (None): starting; none
    under way: nothing."""
    words = "starting" if work is None else ("nothing under way" if not work else "; ".join(piece_said(e, now or datetime.datetime.now()) for e in work))
    return "making the world this code reads, %.0f s so far: %s" % (secs, words)


def piece_said(e, now):
    """ONE PIECE OF WORK UNDER WAY IN WORDS, one rule for every piece: its work, its step, its count and the time left AT THAT COUNT'S OWN RATE
    (from the moment the count began, never the piece: a second step is timed from its own beginning) - a piece with no count, since when."""
    c = e.get("count")
    parts = [e["step"]] if e.get("step") else []
    if c and c.get("total"):
        took = (now - datetime.datetime.fromisoformat(c["since"])).total_seconds()
        parts.append("%s of %s %s" % (format(c["done"], ","), format(c["total"], ","), c["unit"]))
        parts.append("about %.0f min" % (took / c["done"] * (c["total"] - c["done"]) / 60) if c["done"] else "%.0f s on its first" % took)
    else:
        parts.append("since %s" % e["since"][11:19])
    return "%s: %s" % (e["work"], ", ".join(parts))


def suite_state():
    """THE STATE THIS SUPERVISOR GIVES ITS SUITES (the gate's and the nightly's): its own folder, so their run logs stand across gates (suite.py)."""
    return sup_dir() / "suite"


def named(kid_env, grant):
    """A CHILD'S ENVIRONMENT WITH ITS DUTY'S GRANT AND NO OTHER (paths.grant reads it at the child's birth): the words named for it, the pid file of
    the supervisor they count under and its starter - or, named none, no grant at all, whatever the environment it was built from held."""
    out = {k: v for k, v in kid_env.items() if k not in ("ORCHARD_GRANT", "ORCHARD_GRANT_SUP", "ORCHARD_GRANT_BY")}
    if grant:
        out["ORCHARD_GRANT"] = ",".join(sorted(grant))
        out["ORCHARD_GRANT_SUP"] = str(sup_dir() / "supervisor.pid")
        out.setdefault("ORCHARD_SUP_PID", procs.said(procs.me()))       # its starter, as the grant asks it: this supervisor, unless the duty is named another
    return out


def default_children(live, sup_pid, server, server_port=SERVER_PORT, trader=True):
    app = Path(live) / "app"
    kids = [server,
            Child("refresh", [PY, app / "refresh.py", "--process"], cwd=app, env={"ORCHARD_SUP_PID": str(sup_pid), "ORCHARD_SERVER_PORT": str(server_port)}, grant=(paths.WORLD_SAID, paths.KEPT_WORD))]   # THE REFRESH IS ITS OWN PROCESS (2026-11-04): the worker only routes; a crash here is this table's record and storm handling
    if trader:
        kids.append(Child("trader", [PY, app / "trader.py", "--loop"], cwd=live, blocked=lambda: foreign_trader(live), grant=(paths.BOOKS_KIND, paths.KEPT_WORD),
                          probe=trader_fresh, probe_every=60.0, probe_misses=5))   # THE ROUND MARKER AS THE PROBE (2026-09-29): stale three rounds, missed five minutes running = restarted, said
    if trader:
        kids.append(Child("backup", [PY, app / "backup.py", "--loop"], cwd=live, env={"ORCHARD_SUP_PID": str(sup_pid)}, grant=(paths.SAVED_WORK, paths.KEPT_WORD)))   # the saved work committed; the drill's board run kept as every duty's
        kids.append(Child("maker", [PY, app / "maker.py", "--loop"], cwd=app, env={"ORCHARD_SUP_PID": str(sup_pid)}, grant=(paths.KEPT_WORD,)))   # THE MACHINE MAKES WHAT A CHANGED WORLD MAKES NEW (2026-11-06): the tables and lines the saved work reads, before anyone asks, in the background   # THE SAVED WORK COPIED AS IT CHANGES (2026-11-05): below normal priority, reading no heavy data
    gw = gateway_child(live)
    if gw is not None:
        kids.append(gw)
    if settings.get("RECORDING_HOURS", root=live) > 0:     # the recorder runs while the ring keeps anything (settings RECORDING_HOURS): with no hours to keep there is nothing to record
        kids.append(Child("capture", [PY, app / "ring_capture.py", "--to", "http://127.0.0.1:%d" % server_port], cwd=app,   # THE VIDEO RING'S RECORDER (2026-10-28): the browser window that shows Orchard on this machine (nothing else on the screen), ten-second segments posted to the live server, which keeps the hours the machine's ring keeps (library/ring.py)
                          blocked=lambda: None if shutil.which("ffmpeg") else "ffmpeg is not on PATH (winget install Gyan.FFmpeg)"))
    return kids


# ---- what the user experiences, measured ---------------------------------------------------------------------------------------
class Probe:
    """THE SYNTHETIC PROBE AND THE SERVICE LEVEL (2026-11-06, standard practice: what the user experiences measured where it is experienced). Every PROBE_EVERY seconds one of the things the user can load is asked
    through the user's port, in turn (landing.what_the_user_can_load, each exactly as it is asked), and the answer, its seconds and the code that made it are a line of logs/probe.jsonl. The service level is
    the user's own asks, as the server counted them minute by minute (serve.py's slo.jsonl): how many stood over three seconds in the last hour, OF THE RELEASE ANSWERING (2026-11-06: an
    alert at 15:28 named a /books ask of 14:31, before the release that fixed it landed at 14:48 - a rolling hour over two releases alerted on a cause no longer true). Each minute names the release that
    served it and its asks by route: an alert is raised only from the answering release's own asks, and AN ALERT STANDING AT A LANDING STAYS UNTIL THE RELEASE ANSWERING SERVES ITS ROUTE WITHIN THE
    STANDARD (judging each release's hour alone cleared a true alert at the 14:21 landing: /books still 16.9 s on the next release, which had served too few asks to judge) - kept across the
    supervisor's own restarts. A probe that gets no answer, or a server's failure, three times running, and an hour of the user's asks over the level, are alerts."""

    def __init__(self, front=SERVER_PORT, ask=None, things=None, answering=lambda: None, slo=None, kept=None, log=None):
        self.front = front
        self.answering = answering                      # the commit of the release answering now (Versions.sha), asked at each judgement
        self.slo = Path(slo) if slo is not None else logs_dir() / "slo.jsonl"
        self.kept = Path(kept) if kept is not None else sup_dir() / "service_level.json"
        self.standing = kept_read(self.kept, {}, log if log is not None else Log("supervisor"))   # the service level's alert standing: {release that raised it, its route, its words}, or {}
        self.ask = ask if ask is not None else (lambda path: landing.ask(self.front, path, timeout=60))
        self.things = things
        self.reads_list = things is None                # what the user can load, read again each round of the list; a rig's own list stands
        self.turn = 0
        self.last = None
        self.failing = 0
        self.at = 0.0

    def tick(self, now=None):
        now = time.time() if now is None else now
        if now - self.at < PROBE_EVERY:
            return
        self.at = now
        try:
            self.last = self._one()
            failed = self.last["status"] == 0 or self.last["status"] in (502, 503, 504)
        except Exception as ex:                         # A PROBE THAT CANNOT RUN IS A FAILING PROBE: counted like no answer, and its line holds why
            self.last = {"at": now_s(), "error": "the probe could not run: %s: %s" % (type(ex).__name__, str(ex)[:200])}
            failed = True
        self.failing = self.failing + 1 if failed else 0
        self.log_line(self.last)

    def _one(self):
        """The next thing the user can load, asked through the user's port exactly as the page asks it (a rewritten key is an ask the page never makes, and made a reply nobody reads): its line, the reply read by its names (landing.Reply). A list that cannot be read, or holds
        nothing, is the probe unable to run: it raises, and the tick counts it (no other thing is asked in its place)."""
        if self.reads_list and (not self.things or self.turn % len(self.things) == 0):
            self.things = landing.what_the_user_can_load()
        if not self.things:
            raise RuntimeError("what the user can load holds nothing: no thing to ask")
        kind, name, path = self.things[self.turn % len(self.things)]
        self.turn += 1
        got = self.ask(path)
        return {"at": now_s(), "kind": kind, "name": name, "secs": round(got.secs, 2), "status": got.status, "code": (got.code or "")[:12], "refused": got.refused}

    def log_line(self, d):
        try:
            fileio.append_line(logs_dir() / "probe.jsonl", json.dumps(d))
        except OSError:
            pass

    def service_level(self, now=None):
        """{asks, over, slowest, path, release, routes} of the user's asks in the hour before `now` served by the release answering (slo.jsonl's minutes that name it; routes: {route: [asks, over, slowest]})."""
        now = time.time() if now is None else now
        release = self.answering()
        path = self.slo
        asks = over = 0
        slowest, slow_path, routes = 0.0, "", {}
        try:
            with fileio.open_read(path) as f:
                f.seek(max(0, path.stat().st_size - 400_000))
                tail = f.read().decode("utf-8", "replace").splitlines()[1:]
        except OSError:
            tail = []
        for line in tail:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if now - 3600 <= d["minute"] and d["minute"] + 60 <= now and release is not None and d.get("code") == release:   # the minutes ended in the hour before now
                asks += d["asks"]
                over += d["over"]
                if d["slowest"] > slowest:
                    slowest, slow_path = d["slowest"], d["path"]
                for k, (a, o, s) in d.get("routes", {}).items():
                    r = routes.setdefault(k, [0, 0, 0.0])
                    r[0], r[1], r[2] = r[0] + a, r[1] + o, max(r[2], s)
        return {"asks": asks, "over": over, "slowest": slowest, "path": slow_path, "release": release, "routes": routes}

    def events(self, now=None):
        """Two sources, as a Standing. THE PROBE's run of silences is known once a probe has answered since this supervisor was born, or
        PROBE_FAILS have gone unanswered running - one or two silences after its birth say nothing of the run they continue. THE SERVICE
        LEVEL is read from slo.jsonl and its standing kept: known at every reading."""
        ev = Standing()
        known = (self.last is not None and self.failing == 0) or self.failing >= PROBE_FAILS
        ev.add("the probe", ({"probe failing": Alert("%d probes running got no answer, a server's failure or could not run, through port %d, the last: %s" % (self.failing, self.front, json.dumps(self.last)), SESSIONS, "the probe")}
                             if self.failing >= PROBE_FAILS else {}) if known else None)
        sl = self.service_level(now)
        st = self.standing
        raised = sl["asks"] >= SLO_MIN_ASKS and sl["over"] > SLO_OVER * sl["asks"]          # raised only from the answering release's own asks
        if raised or (st and st["release"] == sl["release"] and sl["over"] > 0):          # standing for this release while its hour still holds an ask over the standard: its words as they stand
            st = {"release": sl["release"], "route": sl["path"].split("?", 1)[0][:80],
                  "text": "%d of the user's %d asks in the last hour of the release answering (%s) stood over %.0f s; the slowest %.1f s: %s" % (sl["over"], sl["asks"], sl["release"][:7], landing.ASK_STANDARD_S, sl["slowest"], sl["path"])}
        elif st and (st["release"] == sl["release"] or self._served(sl, st["route"])):
            st = {}                                                                         # its own release's hour holds no ask over the standard, or the release answering since has served its route within it
        if st != self.standing:
            self.standing = st
            kept_write(self.kept, st)
        ev.add("the service level", {"service level missed": Alert(st["text"] if st["release"] == sl["release"] else "%s - held: the release answering now (%s) has not served %s within %.0f s in its last hour" % (
            st["text"], (sl["release"] or "none")[:7], st["route"], landing.ASK_STANDARD_S), SESSIONS, "the service level")} if st else {})
        return ev

    @staticmethod
    def _served(sl, route):
        """Has the release answering served `route` within the standard in its hour: asked, none over."""
        r = sl["routes"].get(route)
        return r is not None and r[0] > 0 and r[1] == 0


PROBE_EVERY = 60.0                                    # seconds between two probes: one of the things the user can load each time, the whole list in about three hours
PROBE_FAILS = 3                                       # probes running with no answer before it is an alert: one is a blip, three are an outage
SLO_OVER = 0.01                                       # THE SERVICE LEVEL: 99 % of the user's asks within the standard, over an hour
SLO_MIN_ASKS = 20                                     # an hour with fewer asks says nothing of a percentage


def disk_line():
    """THE DISK LINE (2026-11-10, the third thing to make impossible: a release left alive while a page it served is open must not
    pin old world files unseen): the free bytes of the machine's data disk, and the world files on it no release reads - a cube its json no longer names, a
    membership no listed release's code reads - each held by some process's map (Windows refuses to remove a mapped file) or the next sweep's to take
    (world.held_files). Measured that day: a process lets go of a map only when an ask makes it read the world again, or when it exits."""
    try:
        import world as _wd
        held = _wd.held_files()
        lay = _wd.last_lay()
        return {"free": shutil.disk_usage(str(paths.LOCAL)).free, "held": sum(b for _p, b in held), "files": [p.name for p, _b in sorted(held, key=lambda x: -x[1])[:6]],
                "need": None if lay is None else lay["bytes"]}
    except Exception as ex:
        return {"error": "the disk could not be read: %s: %s" % (type(ex).__name__, str(ex)[:200])}


class Keeper:
    """THE MACHINE'S KEEPER, ON THE SUPERVISOR'S CLOCK (library/keeper.py): a kept file is removed for one reason, the disk needs its room. Each disk reading
    (disk_line, every 15 s) that finds the free room under the bytes the last laying wrote starts one turn in its own thread - the least recently read of every
    kept folder of every instance on the machine removed until there is room; a turn under way is never doubled. Never inside an ask: no server removes."""

    def __init__(self, log):
        self.log = log
        self.busy = False
        self.last = None                              # {at, removed, bytes}: the last turn's

    def tick(self, disk):
        need = disk.get("need")
        if self.busy or need is None or disk.get("free") is None or disk["free"] >= need:
            return
        self.busy = True
        threading.Thread(target=self._turn, args=(need,), name="the keeper", daemon=True).start()

    def _turn(self, need):
        import keeper
        try:
            gone = keeper.make_room(paths.KEPT_ROOTS, lambda: shutil.disk_usage(str(paths.LOCAL)).free, need, log=self.log.write)
            self.last = {"at": now_s(), "removed": len(gone), "bytes": sum(b for _p, b in gone)}
        except Exception as ex:
            self.log.write("the keeper's turn failed: %s: %s" % (type(ex).__name__, str(ex)[:200]))
        finally:
            self.busy = False


# ---- the version that answers the user --------------------------------------------------------------------------------------------
SERVER_GRANT = (paths.WORLD_SAID, paths.SAVED_WORK, paths.BOOKS_KIND, paths.KEPT_WORD)   # THE RELEASE'S GRANT, named once: what Versions.child names and what an adopted release must say it holds


class Versions:
    """THE VERSION THAT ANSWERS THE USER (2026-11-05, a landing the user never notices; app/landing.py says what it is). A version is a commit in a folder of its own that no pull ever moves, its server on its own ports,
    reading the machine's data and kept files. A green commit gets one beside the version answering; it is warmed; when it stands it takes the user's port and the one before it leaves. One that does not stand stays
    out, and the alert says why. The server is kept across this supervisor's own restart (releases.json; it writes its own log and reads whose pid stands in supervisor.pid): its own file changing is no landing.
    THE RELEASES ARE A SET (2026-11-10; library/releases.py): each on a port the system gives - the one answering the user, one warming
    beside it, and each that has left the port while a page it served is open (it exits when the last such page goes, serve.py's _leave_port). This
    supervisor is the set's one writer: a release is listed from its start with what it says it is (its page's version, its codes), the current one named,
    and an exited one dropped with its folder. The judge of a warm stays on its own port (JUDGE_PORT)."""

    def __init__(self, live, log, sup_pid, front=SERVER_PORT, warm=None):
        self.live, self.log, self.sup_pid, self.front = Path(live), log, sup_pid, front
        self.kept = sup_dir() / "releases.json"
        self.held_kept = sup_dir() / "held.json"
        self.held = kept_read(self.held_kept, {}, log)  # sha -> {at, why}: a version that did not stand is not warmed again until /retry-landing or a new commit
        self.once_kept = sup_dir() / "refused_once.json"
        self.refused_once = kept_read(self.once_kept, {}, log)  # sha -> {at, asks}: what the version answering refused once where the one before it answered, and answered when asked again - an alert while it answers, never a hold
        self.children = []
        self.current, self.sha, self.port = None, None, None
        self.retired = []                             # (the child, its folder, its port): gone from the port, its entry and its folder gone once it has exited
        self.listed = {}                              # port -> {sha, page, pid, codes, at}: every release running, as releases.json holds them
        self.folder_of = {}                           # port -> the folder that release runs from
        self.set_lock = threading.Lock()
        self.warm_fn = warm if warm is not None else self._warm
        self.tail_at = None
        self.waiting = None                            # {sha, why, since}: a candidate whose world waits (world_for), what a person reads where the status is shown
        self._waited = False
        self.asked = None                              # the code whose world was last asked for (world_for): its folder stays
        self.folder_lock = threading.Lock()            # the version folders made and swept, one at a time - never under set_lock, which a status read takes

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=str(self.live), capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")

    def folder(self, sha):
        d = sup_dir() / "versions" / sha[:12]
        if not (d / "app" / "serve.py").exists():
            r = self.git("worktree", "add", "--detach", str(d), sha)
            if r.returncode != 0:
                raise RuntimeError("worktree add %s: %s" % (sha[:7], (r.stderr or r.stdout)[:300]))
        return d

    def _remove_folder(self, d):
        """True once the folder has gone: a process in it refuses it, and the next look tries again (git forgets a worktree it could only half remove, so the files are this look's own to finish)."""
        self.git("worktree", "remove", "--force", str(d))
        self.git("worktree", "prune")
        if Path(d).parent == sup_dir() / "versions":
            shutil.rmtree(d, ignore_errors=True)
        return not Path(d).exists()

    def machine_data(self):
        """Where the machine's data stands: the saved work follows from it (paths.DATA_HOME)."""
        return {"ORCHARD_LOCAL": str(paths.LOCAL)}

    def machine_env(self):
        """A version's folder is its code alone: what is the machine's, the supervisor names - its settings (handed) and its data, the data laid over the settings."""
        return dict(handed(self.live), **self.machine_data())

    def child(self, sha, port, front):
        d = self.folder(sha)
        kid_env = dict(self.machine_env(), ORCHARD_SUP_PID=str(self.sup_pid), ORCHARD_SUP_FILE=str(sup_dir() / "supervisor.pid"), ORCHARD_LOG=str(logs_dir() / "server.log"),
                   ORCHARD_PRIORITY=env.FOREGROUND if front else env.BACKGROUND)   # a release beside the one answering waits in the background until it takes the port
        return Child("server", [PY, d / "app" / "serve.py", str(port), "--worker"] + (["--front", str(self.front)] if front else []), cwd=d / "app", env=kid_env, own_log=True, on_start=self._started, grant=SERVER_GRANT,
                     blocked=(lambda: ("port %d is answered by a server the supervisor did not start - close it" % self.front) if port_answers(self.front) else None) if front else None)

    def _started(self, child):
        if child is self.current:
            self._serving()

    def _write(self):
        with self.set_lock:
            kept_write(self.kept, {"current": self.port, "releases": {str(p): dict(r) for p, r in sorted(self.listed.items())}})

    def _said(self, port):
        """What a release says it is, at its start (serve.py's /landing?do=page): the version of the page it serves and the codes its kept files are made by."""
        return landing._landing(port, "do=page")

    def _list(self, child, sha, port, said=None):
        said = self._said(port) if said is None else said
        with self.set_lock:
            self.listed[port] = {"sha": sha, "page": said["page"], "pid": said["pid"], "proc": said["proc"], "codes": said["codes"], "grant": said.get("grant"), "knows": said.get("knows"), "at": now_s()}   # the process as it says it is (a virtual environment's python.exe is a launcher)
            self.folder_of[port] = Path(child.cwd).parent
        self._write()

    def _unlist(self, port):
        with self.set_lock:
            gone = self.listed.pop(port, None)
            self.folder_of.pop(port, None)
        if gone is not None:
            self._write()

    def _serving(self):
        """The release answering the user has started (a machine's first start, or again after a crash): listed once it answers, as it says it is."""
        ch, sha, port = self.current, self.sha, self.port

        def listed_once_up():
            try:
                self._wait_up(port)
                self._list(ch, sha, port)
            except Exception as ex:
                self.log.write("the release answering could not be listed: %s: %s" % (type(ex).__name__, str(ex)[:200]))
        threading.Thread(target=listed_once_up, name="the release listed", daemon=True).start()

    def first(self, head):
        """The server at this supervisor's start: the release holding the user's port, whichever version it is - asked there what it is (its own port, its commit,
        its process), so nothing kept is trusted for it; the code duty brings it up to the checkout. Else the head started from its own folder. Every other release
        of the set still running (it had left the port while a page it served stayed open) is found too, and goes when it exits."""
        try:
            who = landing._landing(self.front, "do=page")
        except (OSError, ValueError, KeyError):
            who = None                                  # nobody holds the port, or no release does
        if who is not None:
            self.sha, self.port = who["commit"], who["port"]
            self.current = self.child(self.sha, self.port, True)
            self.current.found(procs.heard(who["proc"]))
            self._list(self.current, self.sha, self.port, said=who)
            try:
                landing._landing(self.port, "do=foreground")    # it answers the user: it stands in the foreground, whoever started it
            except OSError as ex:
                self.log.write("the release found could not be told it answers the user: %s" % ex)
        else:
            self.sha, self.port = head, a_port()
            self.current = self.child(head, self.port, True)
        was = kept_read(self.kept, {}, self.log)
        for p, r in (was.get("releases") or {}).items():
            p = int(p)
            if p != self.port and procs.running(procs.heard(r.get("proc"))) and port_answers(p):
                ch = self.child(r["sha"], p, False)
                ch.found(procs.heard(r["proc"]))
                self.retired.append((ch, Path(ch.cwd).parent, p))
                with self.set_lock:
                    self.listed[p] = r
                    self.folder_of[p] = Path(ch.cwd).parent
        self._write()
        self._sweep_folders()
        threading.Thread(target=self._tail, name="the server's log, narrated", daemon=True).start()
        return self.current

    def _sweep_folders(self):
        """Every version folder no running release reads and no candidate's world was last asked for (world_for: its pass, gate and warm) goes - one
        that has left the port reads its own while a page it served is open; a candidate whose gate was red or that was held goes at the next look
        once another is asked, or at once if it was held."""
        with self.folder_lock:
            with self.set_lock:
                keep = {Path(self.current.cwd).parent} | set(self.folder_of.values()) | {Path(d) for _c, d, _p in self.retired}
            if self.asked is not None and self.asked not in self.held:
                keep.add(sup_dir() / "versions" / self.asked[:12])
            for d in (sup_dir() / "versions").glob("*"):
                if d not in keep:
                    self._remove_folder(d)

    def _tail(self):
        """The server writes its own log: its lines reach whoever follows the narration all the same."""
        path = logs_dir() / "server.log"
        at = path.stat().st_size if path.exists() else 0
        while True:
            time.sleep(1.0)
            try:
                size = path.stat().st_size
                if size < at:
                    at = 0
                if size > at:
                    with open(path, "rb") as f:
                        f.seek(at)
                        text = f.read(size - at).decode("utf-8", "replace")
                    at = size
                    for line in text.splitlines():
                        _publish("server", line)
            except OSError:
                pass

    def _provision(self, d):
        """The commit's own provision, in its folder: what it needs installed in the machine's venv before it is stood, or the landing holds it, said
        with the provision's last words."""
        plog = Log("provision")
        r = subprocess.run([PY, str(d / "app" / "provision.py"), "--install"], cwd=str(d), capture_output=True, text=True, timeout=1800, encoding="utf-8", errors="replace")
        lines = ((r.stdout or "") + (r.stderr or "")).splitlines()
        for ln in lines[-40:]:
            plog.write(ln)
        plog.write("provision -> exit %d" % r.returncode)
        if r.returncode != 0:
            raise RuntimeError("its provision stopped (exit %d): %s" % (r.returncode, " / ".join(ln.strip() for ln in lines[-3:])))

    def _warm_env(self):
        return landing_env(**dict(self.machine_env(), ORCHARD_ANSWERING_PORT=str(self.port)))

    def _warm(self, d, port, old_port, glog):
        """The commit's own warm, in its own folder: the commit declares what it is (as it declares its gate). -> its verdict."""
        kid_env = self._warm_env()   # the warm is the landing's   # the user's last hour is asked of the version answering; the comparison of the judge
        p = subprocess.Popen([PY, str(d / "app" / "landing.py"), "--warm", str(port), str(old_port)], cwd=str(d / "app"), env=kid_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        last = None
        for line in p.stdout:
            last = line.strip()
            glog.write("warm: " + last[:400])
        code = p.wait()
        try:
            return json.loads(last)
        except (TypeError, ValueError):
            return {"ready": False, "why": "the warm ended with exit %d and no verdict: %s" % (code, (last or "")[:300])}

    def _wait_up(self, port, limit=180):
        t0 = time.time()
        while time.time() - t0 < limit:
            if landing.ask(port, "/ping", timeout=5).status != 0:
                return
            time.sleep(0.5)
        raise RuntimeError("the new version's server did not answer on %d in %d s" % (port, limit))

    def _stands(self, d, of="this code", said=lambda words: None):
        """WHETHER THE WORLD THE CODE IN FOLDER d READS STANDS CURRENT, as that code says it (app/refresh.py --stands, on the machine's data: a read) -
        the answering release's port named, so a candidate's world is judged with the cubes the answering one holds (refresh.answering_cubes).
        -> its word {stands, why, world, read}; stands None: NOT KNOWN, it had not said within STANDS_LIMIT and was ended, with all it started.
        A READ THAT TAKES TIME SAYS SO: past SAID_EVERY seconds it is said as it goes (said, `of` naming whose world), and the gate's log has it
        as it is first said and as it ends, with its seconds."""
        glog, t0, told, st = Log("gate"), time.time(), False, None
        p = subprocess.Popen([PY, str(d / "app" / "refresh.py"), "--stands"], cwd=str(d / "app"), env=self._world_env(ORCHARD_ANSWERING_PORT=str(self.port)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while True:
            try:
                out, err = p.communicate(timeout=SAID_EVERY)
                break
            except subprocess.TimeoutExpired:
                if time.time() - t0 > STANDS_LIMIT:
                    procs.kill_tree(procs.of(p.pid))
                    out, err = p.communicate()
                    st = {"stands": None, "why": "its code had not said so within %.0f s and was ended" % STANDS_LIMIT, "world": None}
                    break
                said("reading whether the world %s reads stands, %.0f s so far" % (of, time.time() - t0))
                if not told:
                    glog.write("%s: reading whether the world %s reads stands" % (d.name[:7], of))
                told = True
        try:
            st = st or json.loads((out or "").strip().splitlines()[-1])
        except (IndexError, ValueError):
            st = {"stands": False, "why": "its code could not say whether its world stands (exit %d): %s" % (p.returncode, ((err or "") + (out or ""))[-300:]), "world": None}
        if told:
            glog.write("%s: the world %s reads %s, read in %.0f s" % (d.name[:7], of, stands_said(st), time.time() - t0))
        return st

    def _world_env(self, **given):
        """THE ENVIRONMENT OF A CANDIDATE'S WORLD, read or made: the machine's data, no setting of the machine in it at all - no vendor key, no filings contact (an ungated code asks the vendor of
        nothing - what its code would newly ask is asked after the switch by the refresh that holds every word), no live port, a grant only as named.
        Built from the machine's data alone, never from its settings (machine_env): no line of the .env enters it, a setting this version has no name
        for included; settings.without takes out what this supervisor's own environment holds of the settings it knows."""
        out = settings.without(dict(landing_env(**self.machine_data()), **given))
        out.pop("ORCHARD_SERVER_PORT", None)
        return out

    def _fill(self, d, sha, said):
        """THE CANDIDATE'S OWN PASS (app/refresh.py --fill in its folder): it holds the laid locations its code names that the release answering does
        not, and the kept root (named: paths' "new" against the answering release's own word on ORCHARD_ANSWERING_PORT), its own state, no vendor
        key and no live port - so it writes its own world and kept derivations and reads every shared store. said(words): its progress as it goes.
        -> what it saw (refresh.fill's last line), or {ended: words} when its process ended without saying it. What a person reads moves every SAID_EVERY seconds, whether the pass says a line or not."""
        state = sup_dir() / "fill" / sha[:12]
        kid_env = self._fill_env(state)
        flog = Log("fill")
        t0 = time.time()
        p = subprocess.Popen([PY, str(d / "app" / "refresh.py"), "--fill"], cwd=str(d / "app"), env=kid_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = []

        def read():
            for line in p.stdout:
                lines.append(line.strip())
                flog.write("%s: %s" % (sha[:7], lines[-1][:400]))
        reader = threading.Thread(target=read, name="the fill's lines", daemon=True)
        reader.start()
        import refresh
        work_f = state / refresh.STATE_FILES["work"]                  # the pass's work under way, by the refresh's own name for its file
        while reader.is_alive():
            said(fill_said(fileio.read_json(work_f) if work_f.exists() else None, time.time() - t0))
            reader.join(SAID_EVERY)
        code = p.wait()
        try:
            return json.loads(lines[-1])
        except (IndexError, ValueError):
            return {"stands": False, "ended": "its pass ended with exit %d and said nothing of what it saw: %s" % (code, (lines[-1] if lines else "")[:300])}

    def _fill_env(self, state):
        """A candidate's pass's environment: its own state, the answering release's port to read its locations from, the machine's background - and
        the grant this supervisor names it: the laid locations its code names that the answering release does not, and the kept root."""
        state.mkdir(parents=True, exist_ok=True)
        return named(self._world_env(ORCHARD_STATE=str(state), ORCHARD_ANSWERING_PORT=str(self.port), ORCHARD_PRIORITY=env.BACKGROUND), (paths.NEW, paths.KEPT_WORD))

    def _answering_world(self):
        """The world the release answering reads, as it says it (its page's locations) - None when it does not say."""
        try:
            pg = landing._landing(self.port, "do=page") if self.port else {}
        except (OSError, ValueError):
            pg = {}
        return (pg.get("locations") or {}).get("world")

    def world_for(self, sha, said=lambda words: None):
        """THE WORLD THE CODE OF sha READS STANDS, OR THE MACHINE MAKES IT STAND (before its gate, and again before its warm) -> True when it stands.
        A HOLD NEEDS EVIDENCE OF THE CANDIDATE'S OWN FAULT; everything else is a wait (False, asked again next minute, held by nothing, said where
        a person looks: waiting). Not standing at a location of its own: the candidate's own pass (_fill), made only while the answering code's own
        world stands - then the ledger, the store's files and the caches it reads are current for the store as it is - and judged by the one rule on
        this supervisor's own read after it (fill_judged). Not standing at the location the answering code lays: that code's refresh keeps it (a
        wait) - a world's location is its builder's id (world.location), so the code that shares it builds it the same way. The answering release
        not saying its world is not knowing: a wait; so is a code that had not said whether its world stands when its time was up (_stands: None) -
        a slow machine and a slow code look the same, and neither is evidence of a fault."""
        self._waited = False
        try:
            return self._world_for(sha, said)
        finally:
            if not self._waited:
                self.waiting = None

    def _world_for(self, sha, said):
        if sha in self.held:
            return False
        with self.folder_lock:
            self.asked = sha                                 # the folder of the code last asked stays (_sweep_folders): its pass, its gate, its warm
            d = self.folder(sha)
        st = self._stands(d, said=said)
        if st.get("stands"):
            return True
        if st.get("stands", False) is None:
            return self._waits(sha, "the world this code reads %s" % stands_said(st))
        theirs = self._answering_world()
        if theirs is None:
            return self._waits(sha, "the answering release did not say the world it reads: whether this code's world is its own is not known")
        if st.get("world") and Path(st["world"]).resolve() == Path(theirs).resolve():
            return self._waits(sha, "the world it reads is the answering code's (%s), its refresh brings it up: %s" % (theirs, st.get("why")))
        ans = self._stands(self.answering_folder(), "the answering code", said)
        if not ans.get("stands"):
            return self._waits(sha, "the answering code's own world %s: what its pass would read is not settled until that code's refresh has built on it" % stands_said(ans))
        said("making the world this code reads: %s" % st.get("why"))
        went, words = fill_judged(self._fill(d, sha, said), self._stands(d, said=said))
        if went:
            self.log.write("%s: the world its code reads stands (%s), made by its own pass" % (sha[:7], st.get("world")))
            return True
        if went is False:
            return self._waits(sha, words)
        return self._held_world(sha, "the world this code reads (%s): %s" % (st.get("world"), words))

    def answering_folder(self):
        """The folder of the code the release answering runs."""
        return Path(self.current.cwd).parent

    def _waits(self, sha, why):
        """A CANDIDATE WHOSE WORLD WAITS: what a person reads where the status is shown (waiting: which code, on what, since when - served in the status and on
        the page beside what is under way and what is held), said once in the log, held by nothing, asked again at the next look; gone when the
        wait ends (world_for)."""
        self._waited = True
        w = self.waiting or {}
        if (w.get("sha"), w.get("why")) != (sha, why):
            self.log.write("%s waits: %s" % (sha[:7], why))
        self.waiting = {"sha": sha, "why": why, "since": w["since"] if w.get("sha") == sha else now_s()}
        return False

    def _held_world(self, sha, why):
        self.held[sha] = {"at": now_s(), "why": why}
        kept_write(self.held_kept, self.held)
        self.log.write("landing held %s: %s" % (sha[:7], why))
        return False

    def owed(self):
        """THE WORDS THE RELEASE ANSWERING CAN HOLD OF WHAT THIS SUPERVISOR NAMES IT: the words of SERVER_GRANT its own code knows, as it said them when it
        was listed (serve.py's /landing?do=page: knows) - a process never holds a word its code does not know (paths.grant). None: not yet listed."""
        with self.set_lock:
            said = self.listed.get(self.port)
        return None if said is None else sorted(set(SERVER_GRANT) & set(said["knows"]))

    def holds_named(self):
        """WHETHER THE RELEASE ANSWERING HOLDS THE GRANT THIS SUPERVISOR NAMES IT (SERVER_GRANT) - every named word its own code knows (owed) - derived
        from what the release itself said it holds when it was listed (serve.py's /landing?do=page, its grant as read at its birth) - never from who
        started it. A release kept across a restart holds the words of the supervisor that started it: one started by a supervisor of other code (a
        landing that changed the words) says other words; one whose code does not know a named word lacks only that word and is whole. Not yet listed:
        this supervisor started it moments ago, on its own words."""
        with self.set_lock:
            said = self.listed.get(self.port)
        return said is None or said.get("grant") == self.owed()

    def stand(self, sha, doing=contextlib.nullcontext, said=lambda words: None):
        """Is `sha` the version answering, after everything this can do? The one before it answers until the moment it is. `doing`: the
        landing's mark while it runs (Code.doing) - entered only when a version is really stood beside the one answering. A RELEASE THAT HOLDS
        ANOTHER GRANT IS REPLACED BY THE SAME SWITCH: the version answering, on its commit, saying other words than this supervisor names it, has
        its own commit stood beside it as any landing - it answers the user until the replacement takes the port, which then holds this supervisor's words."""
        if sha == self.sha and self.holds_named():
            return True
        if sha in self.held:
            return False
        if sha == self.sha:
            self.log.write("the release answering (%s) says it holds %s, this supervisor names it %s, its code knows %s of them: its own commit is stood beside it" % (sha[:7], (self.listed.get(self.port) or {}).get("grant"), sorted(SERVER_GRANT), self.owed()))
        with doing():
            stood = self._stand(sha, said)
        if stood and not self.holds_named():               # started by this supervisor on its own words and still saying others: a fault of the grant, said once, never stood again in a loop
            self.held[sha] = {"at": now_s(), "why": "the release this supervisor started says it holds %s, named %s, its code knows %s of them" % ((self.listed.get(self.port) or {}).get("grant"), sorted(SERVER_GRANT), self.owed())}
            kept_write(self.held_kept, self.held)
            self.log.write("landing held %s: %s" % (sha[:7], self.held[sha]["why"]))
        return stood

    def _stand(self, sha, said=lambda words: None):
        if not self.world_for(sha, said):                    # THE WORLD ITS CODE READS STANDS AT THE SWITCH: read again before the warm, brought forward by the machine
            return False
        glog = Log("gate")
        t0 = time.time()
        glog.write("%s: a version beside the one answering (%s)" % (sha[:7], (self.sha or "none")[:7]))
        nxt, d, judge, port = None, None, None, None
        try:
            d = self.folder(sha)
            self._provision(d)
            port = a_port()
            nxt = self.child(sha, port, False)
            nxt.start()
            judge = self.child(self.sha, JUDGE_PORT, False)   # the old code, in the background like the new, asked instead of the user's server
            judge.start()
            self._wait_up(port)
            self._list(nxt, sha, port)                       # listed from its start: no sweep takes what it makes while it warms
            self._wait_up(JUDGE_PORT)
            verdict = self.warm_fn(d, port, JUDGE_PORT, glog)
            if verdict["ready"]:
                landing.hand_over(self.port, port, self.front)
        except Exception as ex:
            verdict = {"ready": False, "why": "%s: %s" % (type(ex).__name__, str(ex)[:300])}
        finally:
            if judge is not None:
                judge.stop()
        if not verdict["ready"]:
            if nxt is not None:
                nxt.stop()
            if port is not None:
                self._unlist(port)
            self.held[sha] = {"at": now_s(), "why": verdict["why"]}
            kept_write(self.held_kept, self.held)
            glog.write("%s STAYS OUT, the version answering stays: %s" % (sha[:7], verdict["why"]))
            self.log.write("landing held %s: %s" % (sha[:7], verdict["why"]))
            if d is not None:
                self.retired.append((nxt, d, port))
            return False
        old, old_port, old_sha = self.current, self.port, self.sha
        was_said = (self.listed.get(old_port) or {}).get("grant")      # the words the release it replaces said it held
        nxt.argv += ["--front", str(self.front)]       # from now on a crash of this one binds the port itself, in the foreground
        nxt.env["ORCHARD_PRIORITY"] = env.FOREGROUND
        nxt.blocked = old.blocked
        self.children[self.children.index(old)] = nxt
        self.current, self.sha, self.port = nxt, sha, port
        self._write()                                  # the release answering is the new one: the page it serves is the current one from now
        landing.leave(old_port)                        # the old one leaves the port and lives while a page it served is open
        self.retired.append((old, Path(old.cwd).parent, old_port))
        self.refused_once = {sha: {"at": now_s(), "asks": verdict["refused_once"]}} if verdict.get("refused_once") else {}   # what a person reads of a landing that held nothing: its refusals that stopped when asked again
        kept_write(self.once_kept, self.refused_once)
        what = switch_said(sha, old_sha, was_said)
        self._release_notes(sha, old_sha, time.time() - t0, verdict, what)
        glog.write("%s answers now, %.0f s after the gate: %s" % (sha[:7], time.time() - t0, json.dumps({k: verdict[k] for k in landing.SAID if k in verdict})[:900]) if what is None
                   else "%s answers now, %.0f s after it was stood: %s" % (sha[:7], time.time() - t0, what))
        self.log.write("landing %s: answers now" % sha[:7] if what is None else "release %s: answers now - %s" % (sha[:7], what))
        return True

    def _release_notes(self, sha, was, secs, verdict, what=None):
        """THE RELEASE NOTES AND THE LANDING'S REPORT, WRITTEN BY THE PIPELINE (2026-11-06): what landed (each commit's first line since the version before), when, what its warm measured. A line of releases.jsonl, read by the status."""
        r = self.git("log", "--format=%h %s", "%s..%s" % (was, sha)) if was else None
        commits = [ln[:200] for ln in (r.stdout.splitlines() if r is not None and r.returncode == 0 else [])]
        note = {"at": now_s(), "sha": sha, "from": was, "after_gate_s": round(secs), "commits": commits,
                "warm": {k: verdict.get(k) for k in landing.SAID}}
        if what is not None:                            # a switch that is no landing says what it is: no commit came, the release was replaced
            note["replaced"] = what
        try:
            fileio.append_line(sup_dir() / "releases.jsonl", json.dumps(note))
        except OSError as ex:
            self.log.write("release notes not written: %s" % ex)

    def tick(self):
        """A release that has left: once it has exited, its entry goes from the set and its folder with it - a folder another running release reads stays."""
        for ent in list(self.retired):
            ch, d, port = ent
            if ch is not None and ch.alive():
                continue
            if port is not None:
                self._unlist(port)
            with self.set_lock:
                read = Path(d) in set(self.folder_of.values()) or Path(d) == Path(self.current.cwd).parent
            if read or self._remove_folder(d):
                self.retired.remove(ent)
        self._sweep_folders()

    def status(self):
        try:
            notes = [json.loads(x) for x in (sup_dir() / "releases.jsonl").read_text(encoding="utf-8").splitlines()[-5:]]
        except (OSError, ValueError):
            notes = []
        with self.set_lock:
            running = {str(p): {"sha": r["sha"][:12], "page": r.get("page")} for p, r in sorted(self.listed.items())}
        return {"sha": self.sha, "port": self.port, "held": self.held, "leaving": len(self.retired), "running": running, "releases": notes}


# ---- the code duty --------------------------------------------------------------------------------------------------------------
class Code:
    """Fetch, gate, fast-forward, provision - against the live checkout at `live`, following the remote `follow` (settings UPDATES_FROM, read by the
    supervisor and handed in; None: no remote - nothing is fetched, queued, promoted, pulled or run nightly, the checkout's own head is what
    answers). gate_cmds=None runs GATE_RIGS in the worktree (the rig injects its own commands)."""

    def __init__(self, live, log, follow, gate_cmds=None):
        self.live = Path(live)
        self.log = log
        self.follow = follow                          # the git remote this machine follows and lands, by its name; None: none
        self.gate_cmds = gate_cmds
        self.versions = None                          # the version answering (Versions); none in a rig of the code duty alone
        self.head = None
        self.reads = 0                                # how many times the heads were read: a failing ask about a head is asked again at the next read, never at every tick
        self.origin = None
        self.head_subject = ""
        self.head_when = ""
        self.fetch_at = None
        self.fetch_ok_at = None
        self.fetch_err = None
        self.fetch_err_since = None
        self.kept = sup_dir() / "gates.json"
        self.gate = kept_read(self.kept, {}, log)     # sha -> the gate's verdict; a commit is gated once - KEPT ACROSS THE SUPERVISOR'S RESTARTS (2026-10-03)
        self.pull = None                              # the last fast-forward attempt
        self.landed_at = None
        self.candidate = None                         # origin/candidate - THE CANDIDATE (2026-10-05): new work is pushed there, never to main
        self.candidate_ahead = False                  # the candidate has commits main has not (main its ancestor, or the two diverged)
        self.refused_kept = sup_dir() / "refused.json"
        self.queue_refused = kept_read(self.refused_kept, {}, log)   # queue branch -> (its tip, the files that would not apply on main): a verdict on the tip, left until its tip moves - KEPT ACROSS THE SUPERVISOR'S RESTARTS, as a gate's verdict is
        self.queue_held = None                        # queue branch -> (its tip, why no line opens the door for it), as the queue's last look found them; None until its first look since this supervisor was born
        self.looked_at = None                         # when the code duty's last tick ended - its look at the door for the candidate and main, the promotion and the pull; None until its first
        self.batch_kept = sup_dir() / "batch.json"
        self.batch = kept_read(self.batch_kept, {"cand": None, "tips": [], "alone": []}, log)   # THE ONE CANDIDATE: the candidate the queue built and the [name, tip] it holds, in push order; alone: a red batch's tips, built one at a time
        self.transcripts = transcripts_of(self.live)  # the app's own folder for this project: the one place the door reads a review
        self.held = {}                                # "candidate" / "main" -> (its sha, why no line opens the door for it), at this look
        self.records_lock = threading.Lock()          # the records' one writer: the status server's /review and the queue's builds
        self.promote = None                           # the last promotion attempt: {at, sha, ok, why, text}
        self.nightly_kept = sup_dir() / "nightly.json"
        self.nightly = kept_read(self.nightly_kept, {}, log)   # THE FULL SUITE ONCE PER FROZEN MOMENT (2026-10-31): {moment, sha, ok, at, secs, tail}
        self.moment_at = 0.0                          # when the frozen moment was last read
        self.under_way = None                         # WHAT THE CODE DUTY IS DOING NOW: None, or {what: gate | landing | nightly, sha, since} - set where each is entered, cleared where it ends (doing); served in the status (library/supervisor_doing.py reads it)

    def git(self, *args, timeout=60):
        r = subprocess.run(["git", *args], cwd=str(self.live), capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()

    def refresh_heads(self):
        self.reads += 1
        c, out, _ = self.git("rev-parse", "HEAD")
        self.head = out if c == 0 and out else None
        c, out, _ = self.git("rev-parse", "%s/main" % self.follow) if self.follow is not None else (1, "", "")
        self.origin = out if c == 0 and out else None   # the followed remote's main, as last fetched
        c, out, _ = self.git("log", "-1", "--format=%s%n%ci", "HEAD")
        if c == 0:
            parts = out.split("\n")
            self.head_subject = parts[0][:140]
            self.head_when = parts[1] if len(parts) > 1 else ""
        c, out, _ = self.git("rev-parse", "--verify", "-q", "%s/candidate" % self.follow) if self.follow is not None else (1, "", "")
        self.candidate = out if c == 0 and out else None
        self.candidate_ahead = bool(self.candidate and self.origin and self.candidate != self.origin
                                    and self.git("merge-base", "--is-ancestor", self.candidate, self.origin)[0] != 0)

    def fetch(self):
        self.fetch_at = time.time()
        try:
            c, out, err = self.git("fetch", "-q", "--prune", self.follow, timeout=90)   # what origin no longer holds is gone here too: a deleted queue branch is no longer queued
            if c == 0:
                self.fetch_ok_at = time.time()
                self.fetch_err = None
                self.fetch_err_since = None
            else:
                self._fetch_failed(err or out or "exit %d" % c)
        except Exception as ex:
            self._fetch_failed(str(ex))
        self.refresh_heads()

    def _fetch_failed(self, text):
        self.fetch_err = text[:300]
        self.fetch_err_since = self.fetch_err_since or time.time()
        self.log.write("fetch failed: " + self.fetch_err)

    @contextlib.contextmanager
    def doing(self, what, sha):
        """WHAT THE SUPERVISOR IS DOING NOW: `what` (gate, landing, nightly) for `sha`, from this moment until it ends, however it ends."""
        self.under_way = {"what": what, "sha": sha, "since": now_s()}
        try:
            yield
        finally:
            self.under_way = None

    def run_gate(self, sha, base=None):
        """The commit in its own worktree, the rigs run there, then the suite steps its commits since `base` declare (proves). The verdict is
        kept per commit."""
        with self.doing("gate", sha):
            return self._run_gate(sha, base)

    def _run_gate(self, sha, base):
        wt = sup_dir() / "gate"
        t0 = time.time()
        glog = Log("gate")
        glog.write("gate for %s" % sha[:7])
        res = {"ok": True, "tail": [], "rigs": 0}
        try:
            if wt.exists():
                self.git("worktree", "remove", "--force", str(wt))
                shutil.rmtree(wt, ignore_errors=True)
            self.git("worktree", "prune")
            c, out, err = self.git("worktree", "add", "--detach", str(wt), sha, timeout=120)
            if c != 0:
                res = {"ok": False, "tail": ["worktree add failed: " + (err or out)[:300]], "rigs": 0}
            else:
                kid_env = rig_env(wt)      # the gate is the landing's: its rigs stand there, above every session's work, each on the one hand state of this gate (rig_runs.hand_state)
                if self.gate_cmds is None:                 # THE COMMIT DECLARES ITS GATE (2026-10-03): its own rigs and suite, asked of its own code - a commit that removes a rigged file is gated by its own list, never by the one this process started with
                    gl = subprocess.run([PY, "app/supervisor.py", "--gate-list"], cwd=str(wt), capture_output=True, text=True, timeout=120, env=kid_env, encoding="utf-8", errors="replace")
                    declared = json.loads(gl.stdout) if gl.returncode == 0 else None
                    if not declared or not declared.get("rigs") or not declared.get("suite"):
                        raise RuntimeError("the commit's gate list could not be read: %s" % ((gl.stderr or gl.stdout or "").strip()[-300:] or "exit %d" % gl.returncode))
                    cmds = [[PY, *rig.split()] for rig in declared["rigs"]]
                else:
                    cmds = list(self.gate_cmds)
                suite = []
                if self.gate_cmds is None:                 # the real gate ends with the UI suite: the steps the commits declare, on the frozen world, the suite's own state
                    _c, bodies, _e = self.git("log", "--format=%B%x00", *(["%s..%s" % (base, sha)] if base else ["-1", sha]), timeout=60)
                    said = proves(bodies.split("\x00"))
                    asked = gate_suite(said, self.nightly.get("suite_secs"))
                    glog.write("the steps it proves: %s" % (said or "none (rigs only)"))
                    senv = landing_env(ORCHARD_LOCAL=str(paths.LOCAL), ORCHARD_STATE=str(suite_state()))   # the machine's data, read by the suite as of the frozen world's moment (nothing asked of a feed, so no key); the suite's own state, its logs kept there across gates
                    if asked:
                        glog.write("the suite's cap: %d s (its measured length: %s)" % (asked[1], self.nightly.get("suite_secs") or "none yet"))
                        suite = [("suite", [PY, *declared["suite"].split()] + asked[0], senv, asked[1] + SUITE_GRACE)]
                res = gate_runs(wt, cmds, suite, kid_env, glog.write, sha[:7], rig_table())
        except Exception as ex:
            res = {"ok": False, "tail": ["gate error: %s" % ex], "rigs": res.get("rigs", 0)}
        res.update(at=now_s(), secs=round(time.time() - t0, 1), sha=sha, worktree=str(wt))
        self.gate[sha] = res
        self.gate = dict(sorted(self.gate.items(), key=lambda kv: kv[1].get("at") or "")[-50:])   # the last fifty commits' verdicts
        kept_write(self.kept, self.gate)
        self.log.write("gate %s: %s (%s, %ss)" % (sha[:7], "ok" if res["ok"] else "RED", rig_runs.count_said(res), res["secs"]))
        return res

    def _queued(self):
        """[(name, tip)], the oldest first: what the sessions have handed to the queue (the followed remote's queue/<name> branches)."""
        refs = "refs/remotes/%s/" % self.follow
        c, out, _ = self.git("for-each-ref", "--sort=committerdate", "--format=%(refname) %(objectname)", refs + QUEUE)
        got = []
        for line in out.splitlines() if c == 0 else []:
            ref, sha = line.split()
            got.append((ref[len(refs):], sha))
        return got

    def review_records(self):
        """Every record app/review.py wrote, the rolled file first."""
        out = []
        for f in (sup_dir() / "reviews.jsonl.1", sup_dir() / "reviews.jsonl"):
            if f.exists():
                for line in fileio.read_bytes(f).decode("utf-8", "replace").splitlines():
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        return out

    def door(self, sha, _from=()):
        """THE DOOR (ROLES BY MODEL, part 2): the live checkout takes a commit only when the door opens for it - asked at the three places a
        commit is acted on: the queue before a build, the promotion before a gate is spent on origin/candidate, the landing before the gate
        of an origin/main the live head is not at. One rule for every commit; the supervisor's own restart, the nightly and the warm read
        nothing of this. It opens when a kept pointer's line names the commit - a Fable model's accept or the owner's land, read from one line
        of a transcript in the app's own folder for this project by transcript_line.said_by and .named, the one reading the hook imports too - or when the commit
        is the queue's own build of a tip it opens for (a kept pointer too, followed to the tip's line each time it is asked; never a verdict
        kept). Returns (the words saying what opened it, None), or (None, [why each record pointing at this commit is no review])."""
        try:
            since = review.commit_time(sha, self.live)
        except ValueError:
            return None, ["the commit's own moment cannot be read here"]
        why, built, unopened, seen = [], [], [], set()
        for rec in self.review_records():
            if rec.get("sha") != sha:
                continue
            if rec.get("kind") == "built":
                if rec.get("of") in seen:
                    continue
                seen.add(rec.get("of"))
                tip = rec.get("of") or ""
                if tip == sha or tip in _from:
                    why.append("its build names itself")
                    continue
                words, no = self.door(tip, _from + (sha,))
                if words:
                    built.append("built from %s, %s" % (tip[:7], words))
                else:
                    unopened.append("its build's tip %s: %s" % (tip[:7], "; ".join(no)))
                continue
            words, no, _ = self._read_review(rec, sha, since)
            if words:
                return words, None
            why.append(no)
        if built and not unopened:
            return " | ".join(built), None              # ONE CANDIDATE OF SEVERAL TIPS opens when every tip it holds opens, and says each
        return None, why + unopened or ["no record points at it"]

    def keep_record(self, rec):
        """THE RECORDS' ONE WRITER: a pointer handed in once its line opens the door (take_review), or the queue's build of a tip. A pointer
        already kept - the same commit, the same line - is not kept again. Returns whether it was kept now."""
        with self.records_lock:
            same = lambda r: (r.get("sha"), r.get("transcript"), r.get("offset"), r.get("of")) == (rec.get("sha"), rec.get("transcript"), rec.get("offset"), rec.get("of"))
            if any(same(r) for r in self.review_records()):
                return False
            fileio.append_line(sup_dir() / "reviews.jsonl", json.dumps(dict(rec, kept=now_s())))
            return True

    @staticmethod
    def line_of(rec):
        """THE LINE A POINTER NAMES, in the one form the door reads it: the transcript's path resolved and its case folded, the byte it
        seeks to an integer - so one line is one pointer, however it was spelled when handed."""
        return os.path.normcase(str(Path(rec["transcript"]).resolve())), int(rec["offset"])

    def take_review(self, handed):
        """THE ACCEPT'S ANSWER IS THE DOOR'S OWN READING: a pointer app/review.py hands in ({written, transcript, offset}) is read as the door
        reads it, against the one commit its sha names here, and kept only when its line opens the door for that commit - kept as the door
        read it, never as it was handed: the line in its one form (line_of), its kind the one said_by read from it. A line that is no
        accept and no land keeps nothing, whatever else is handed. Returns {"sha", "opened": the words} or {"why"} - what review.py prints
        and exits by."""
        try:
            sha = review.resolve(handed.get("written"), self.live)
            since = review.commit_time(sha, self.live)
        except (review.Refused, ValueError) as ex:
            return {"why": "the supervisor cannot read the commit it names: %s" % ex}
        try:
            path, off = self.line_of(handed)
        except (KeyError, TypeError, ValueError, OSError) as ex:
            return {"sha": sha, "why": "the pointer names no line (%r)" % (ex,)}
        ptr = {"sha": sha, "transcript": path, "offset": off}
        words, why, kind = self._read_review(ptr, sha, since)
        if words is None:
            return {"sha": sha, "why": why}
        self.keep_record(dict(ptr, kind=kind))
        return {"sha": sha, "opened": words}

    def _hold(self, where, sha, why):
        """What the door holds back at this look, said once per commit."""
        if self.held.get(where, (None,))[0] != sha:
            self.log.write("%s %s: held - no review (%s); a review or the owner's `land %s` opens it" % (where, sha[:7], "; ".join(why), sha[:7]))
        self.held[where] = (sha, why)

    def _look_at_queue(self):
        """What is held or refused in the queue is a fact of this look: a branch deleted, or moved on, takes its alert with it."""
        queued = dict(self._queued())
        if self.queue_held is not None:
            self.queue_held = {n: v for n, v in self.queue_held.items() if queued.get(n) == v[0]}
        self._refused({n: v for n, v in self.queue_refused.items() if queued.get(n) == v[0]})

    def _refused(self, refused):
        """The queue's refusals as they now stand, kept when they change."""
        if refused != self.queue_refused:
            self.queue_refused = refused
            kept_write(self.refused_kept, refused)

    def _read_review(self, rec, tip, since):
        """One record's line, read: (the words saying it opens the door for tip, None, its kind - "accept" or "word", as said_by read the
        line) or (None, why it does not, None)."""
        try:
            path, off = self.line_of(rec)
        except (KeyError, TypeError, ValueError, OSError) as ex:
            return None, "its pointer names no line (%r)" % (ex,), None
        if os.path.dirname(path) != os.path.normcase(str(self.transcripts.resolve())):
            return None, "its line is not in a transcript of this project's own folder (%s)" % path, None
        try:
            with open(path, "rb") as f:
                f.seek(off)
                d = json.loads(f.readline())
        except (OSError, ValueError) as ex:
            return None, "its line cannot be read at byte %s of %s (%s)" % (off, path, ex), None
        who = transcript_line.said_by(d)
        if who is None:
            return None, "its line is neither a model's nor the owner's own typing (a peer, a brief, a task notice, a scheduled prompt, a tool's result)", None
        try:
            moment = datetime.datetime.fromisoformat(str(d.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None, "its line carries no moment", None
        if moment < since:
            return None, "its line is older than the commit, so it cannot name it", None
        names = [(how, p_) for how, p_ in transcript_line.named(d) if tip.startswith(p_)]
        if not names:
            return None, "its line names no accept and no land of %s" % tip[:7], None
        for how, p_ in names:
            try:
                review.resolve(p_, self.live)
            except review.Refused as ex:
                return None, "its line's %s %s: %s" % (how, p_, ex), None
            if how == "accept" and who[0] == "model":
                if transcript_line.is_fable(who[1]):
                    return "accepted by %s at %s" % (who[1], d.get("timestamp")), None, "accept"
                return None, "its accept was written by %s, not a Fable model" % who[1], None
            if how == "land" and who[0] == "owner":
                return "on the owner's word, said at %s on %s" % (d.get("timestamp"), who[1]), None, "word"
        return None, "its line names %s, which this kind of line cannot say" % ", ".join("%s %s" % n for n in names), None

    def _candidate_done(self):
        """The candidate went as far as it can: red at its gate, built on a main that has moved on, or a version that stayed out. Its work is the session's to push to the queue again; the queue goes on."""
        cand = self.candidate
        g = self.gate.get(cand) if cand else None
        return bool(cand and ((g is not None and not g["ok"]) or self.git("merge-base", "--is-ancestor", self.origin, cand)[0] != 0
                              or (self.versions is not None and cand in self.versions.held)))

    def _from_queue(self):
        """THE MERGE QUEUE TAKES EVERYTHING ACCEPTED AS ONE CANDIDATE: a session pushes its work to queue/<name> whenever it is proven, on any
        base. When nothing waits on the candidate, every tip the door opens for is rebuilt on main here in push order, each on the ones before
        it (the design log appends by union), into ONE candidate: one gate (its commits' Proves steps together), one warm, one landing; their
        branches go. A tip that does not apply on main is left, with an alert naming its files, until its tip moves; one that applies on main
        but not on the tips before it is left out of this candidate and said, and goes with the next look. A candidate of several tips that
        went no further (red at its gate, built on a main that moved on, a version that stayed out) is built again from its tips one at a
        time, in push order, so the one that fails is found and the others land. The door is asked before a build; while origin/main is a
        commit it does not open for, nothing is built on it. A build is kept as a pointer to each of its tips, so the door opens for it as
        for its tips, whichever supervisor asks."""
        if self.head and self.origin and self.head != self.origin and self.door(self.origin)[0] is None:
            return
        b = self.batch
        if b["cand"] is not None and b["cand"] == self.candidate and len(b["tips"]) > 1 and self._candidate_done():
            self.log.write("candidate %s of %s went no further: its tips are built again one at a time, in push order" % (b["cand"][:7], ", ".join("%s (%s)" % (n, t[:7]) for n, t in b["tips"])))
            self.batch = b = {"cand": None, "tips": [], "alone": b["alone"] + b["tips"]}
            kept_write(self.batch_kept, b)
        while b["alone"]:
            (name, tip), rest = b["alone"][0], b["alone"][1:]
            self.batch = b = dict(b, alone=rest)
            kept_write(self.batch_kept, b)
            opened, why = self.door(tip)
            if opened is None:
                self.log.write("queue %s (%s): not built alone - no review (%s)" % (name, tip[:7], "; ".join(why)))
                continue
            self._build([(name, tip, opened)])
            return
        ready, held, was = [], {}, self.queue_held or {}   # the log says a tip held once per tip and per supervisor: before the first look nothing was said here
        for name, tip in self._queued():
            if self.queue_refused.get(name, (None,))[0] == tip:
                continue
            opened, why = self.door(tip)
            if opened is None:
                if was.get(name, (None,))[0] != tip:
                    self.log.write("queue %s (%s): held - no review (%s); a review or the owner's `land %s` opens it" % (name, tip[:7], "; ".join(why), tip[:7]))
                held[name] = (tip, why)
                continue
            ready.append((name, tip, opened))
        self.queue_held = held                         # the look, whole: what a reader sees is one look's, never half of one
        if ready:
            self._build(ready)

    def _build(self, tips):
        """[(name, tip, the words that opened the door)], in push order -> one candidate on main holding every tip that applies on the ones
        before it, pushed, its tips' branches gone; nothing pushed when none applies."""
        wt = sup_dir() / "queue"
        self.git("worktree", "remove", "--force", str(wt))
        shutil.rmtree(wt, ignore_errors=True)
        self.git("worktree", "prune")
        c, out, err = self.git("worktree", "add", "--detach", str(wt), self.origin, timeout=120)
        if c != 0:
            self.log.write("queue: the worktree could not be made: %s" % (err or out)[:200])
            return
        here = lambda *a: subprocess.run(["git", *a], cwd=str(wt), capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        cur, taken = self.origin, []
        for name, tip, opened in tips:
            co = here("checkout", "-q", "--detach", tip)
            r = here("rebase", cur) if co.returncode == 0 else co      # a tip that cannot be checked out is said as one that does not apply, never taken as built
            if r.returncode != 0:
                files = here("diff", "--name-only", "--diff-filter=U").stdout.split()
                here("rebase", "--abort")
                if cur == self.origin:
                    self._refused(dict(self.queue_refused, **{name: [tip, files]}))
                    self.log.write("queue %s (%s) does not apply on main %s: %s" % (name, tip[:7], self.origin[:7], ", ".join(files) or (r.stderr or r.stdout)[-200:]))
                else:
                    self.log.write("queue %s (%s) left out of this candidate: it does not apply on %s before it (%s); it goes with the next look"
                                   % (name, tip[:7], ", ".join(n for n, _t, _o in taken), ", ".join(files) or (r.stderr or r.stdout)[-200:]))
                continue
            cur = here("rev-parse", "HEAD").stdout.strip()
            taken.append((name, tip, opened))
        if not taken:
            return
        for _n, tip, _o in taken:
            self.keep_record({"kind": "built", "sha": cur, "of": tip})   # kept BEFORE the push: a supervisor ended after it strands nothing; a build never pushed is a pointer nothing asks for
        queued = dict(self._queued())
        gone = [":refs/heads/" + n for n, tip, _o in taken if queued.get(n) == tip]   # a tip built alone again has no branch left to take
        p = self.git("push", "-q", self.follow, "+%s:refs/heads/candidate" % cur, *gone, timeout=120)   # the candidate is the queue's own: one that went as far as it can is replaced
        self.log.write("queue %s -> candidate %s on main %s: %s; %s" % (" + ".join("%s (%s)" % (n, t[:7]) for n, t, _o in taken), cur[:7], self.origin[:7],
                                                                      "ok" if p[0] == 0 else "REFUSED " + (p[2] or p[1])[:200], " | ".join(o for _n, _t, o in taken)))
        self._refused({n: v for n, v in self.queue_refused.items() if n not in {n_ for n_, _t, _o in taken}})
        self.batch = dict(self.batch, cand=cur, tips=[[n, t] for n, t, _o in taken])
        kept_write(self.batch_kept, self.batch)
        self.fetch()

    def _promote(self):
        """THE CANDIDATE (2026-10-05, gated promotion - the merge queue's way): new work is pushed to origin/candidate, never to main.
        A candidate ahead of main (main its ancestor) is gated once; green, this pushes it to origin/main and the landing in tick takes
        it on the kept verdict - one gate run per change, main only ever holding gated commits, the live code only ever a green one.
        Red, main and the live code stay where they are (the alert names the commit; the next candidate is gated in its place). A
        candidate that has diverged from main (main moved without it) is said and left alone - nothing is ever forced."""
        if not self.candidate_ahead or self._candidate_done():
            self._from_queue()
        cand, main = self.candidate, self.origin
        if not (cand and main and self.candidate_ahead):
            self.held.pop("candidate", None)
            return
        if self.git("merge-base", "--is-ancestor", main, cand)[0] != 0:
            if not (self.promote and self.promote.get("sha") == cand and self.promote.get("why") == "diverged"):
                self.log.write("candidate %s has diverged from main %s - not promoted: push a candidate built on main" % (cand[:7], main[:7]))
            self.promote = {"at": now_s(), "sha": cand, "ok": False, "why": "diverged",
                            "text": "the candidate %s is not built on main %s (main moved without it)" % (cand[:7], main[:7])}
            return
        opened, why = self.door(cand)
        if opened is None:
            self._hold("candidate", cand, why)
            return
        self.held.pop("candidate", None)
        if cand not in self.gate and not self.world_for(cand):
            return
        g = self.gate.get(cand) or self.run_gate(cand, main)
        if not g["ok"] or not self.stand(cand):
            return
        c, out, err = self.git("push", "-q", self.follow, "%s:refs/heads/main" % cand, timeout=120)
        self.promote = {"at": now_s(), "sha": cand, "ok": c == 0, "why": "pushed" if c == 0 else "push refused", "text": (err or out)[:300]}
        self.log.write("promote %s -> main: %s; %s" % (cand[:7], "ok" if c == 0 else "REFUSED - " + (err or out)[:200], opened))
        if c == 0:
            self.fetch()                              # origin/main now names the candidate: the landing below takes it on its kept verdict

    def world_for(self, sha):
        """THE WORLD THE CODE OF sha READS STANDS BEFORE ITS GATE, MADE BY THE MACHINE WHERE IT DOES NOT (Versions.world_for): its reading and its
        making are what the code duty is doing, said as they go ('making the world this code reads: n of N, about T')."""
        if self.versions is None:
            return True

        def said(words):
            if (self.under_way or {}).get("what") != "the world it reads":
                self.under_way = {"what": "the world it reads", "sha": sha, "since": now_s()}
            self.said(words)
        try:
            return self.versions.world_for(sha, said)
        finally:
            if (self.under_way or {}).get("what") == "the world it reads":
                self.under_way = None

    def said(self, words):
        """What the work under way says as it goes (a candidate's pass, before its gate or inside its landing): beside what is under way."""
        if self.under_way is not None:
            self.under_way["said"] = words

    def stand(self, sha):
        """A green commit is live only once its version answers (Versions): the checkout follows that, never the other way."""
        return self.versions is None or self.versions.stand(sha, doing=lambda: self.doing("landing", sha), said=self.said)

    def tick(self):
        """One minute's duty. True when a pull landed. Its end is the moment its look is known (looked_at): the door asked of the candidate
        and of main, the promotion and the pull tried as far as they go."""
        landed = self._duty()
        self.looked_at = time.time()
        return landed

    def _duty(self):
        if self.follow is None:                       # no remote followed: no fetch, no queue, no candidate, no main to pull - the checkout's own head is what answers
            self.refresh_heads()
        else:
            self.fetch()
            self._look_at_queue()
            self._promote()
        if not (self.head and self.origin) or self.head == self.origin:
            self.held.pop("main", None)
            if self.head:
                self.stand(self.head)                  # a server found running on another commit is brought up to this checkout's
            return False
        opened, why = self.door(self.origin)
        if opened is None:
            self._hold("main", self.origin, why)
            return False
        self.held.pop("main", None)
        if self.origin not in self.gate and not self.world_for(self.origin):
            return False
        g = self.gate.get(self.origin) or self.run_gate(self.origin, self.head)
        if not g["ok"] or not self.stand(self.origin):
            return False
        frm = self.head
        c, out, err = self.git("merge", "--ff-only", self.origin, timeout=120)
        self.refresh_heads()
        self.pull = {"at": now_s(), "from": frm[:7], "to": self.origin[:7], "ok": c == 0, "text": (err or out)[:300]}
        self.log.write("pull %s -> %s: %s" % (frm[:7], self.origin[:7], "ok" if c == 0 else "NOT fast-forward - left alone: " + (err or out)[:200]))
        if c != 0:
            return False
        self.landed_at = time.time()
        return True

    def moment(self):
        """The frozen moment as the live code reads it (app/proving.py: the end of the world's last candle), epoch ms; None when unread."""
        try:
            r = subprocess.run([PY, str(self.live / "app" / "proving.py")], cwd=str(self.live), capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
            m = re.search(r"the frozen moment: (\d+)", r.stdout or "")
            return int(m.group(1)) if m else None
        except Exception:
            return None

    def nightly_tick(self, every=900.0):
        """THE FULL SUITE ONCE PER FROZEN MOMENT (2026-10-31: a push proves the steps it declares; the whole suite runs once a
        night on the frozen world, its failures the next morning's first work): when the live code is current and no candidate waits, the
        moment is read (every `every` seconds) and, moved since the last run, the live code's whole suite runs on it in its own worktree.
        The verdict is kept; a failure is an alert (active_events)."""
        if self.gate_cmds is not None or not (self.head and self.origin) or self.head != self.origin or self.candidate_ahead:
            return None
        if time.time() - self.moment_at < every:
            return None
        self.moment_at = time.time()
        mo = self.moment()
        if mo is None or self.nightly.get("moment") == mo:
            return None
        return self.run_nightly(self.head, mo)

    def run_nightly(self, sha, mo):
        """The live code's whole suite on the frozen world at moment `mo`, in the nightly worktree; the verdict kept."""
        with self.doing("nightly", sha):
            return self._run_nightly(sha, mo)

    def _run_nightly(self, sha, mo):
        wt = sup_dir() / "nightly"
        t0 = time.time()
        nlog = Log("gate")
        nlog.write("nightly suite for %s at the moment %s" % (sha[:7], time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(mo / 1000))))
        length = self.nightly.get("suite_secs")
        res = {"ok": False, "tail": [], "moment": mo, "sha": sha, "suite_secs": length}
        try:
            if wt.exists():
                self.git("worktree", "remove", "--force", str(wt))
                shutil.rmtree(wt, ignore_errors=True)
            self.git("worktree", "prune")
            c, out, err = self.git("worktree", "add", "--detach", str(wt), sha, timeout=120)
            if c != 0:
                res["tail"] = ["RED: worktree add failed: " + (err or out)[:300]]
            else:
                kid_env = landing_env(ORCHARD_LOCAL=str(paths.LOCAL), ORCHARD_STATE=str(suite_state()))
                gl = subprocess.run([PY, "app/supervisor.py", "--gate-list"], cwd=str(wt), capture_output=True, text=True, timeout=120, env=kid_env, encoding="utf-8", errors="replace")
                declared = json.loads(gl.stdout)
                rigs_red, rigs_said, rigs_ok = nightly_rigs(wt, declared["rigs"], nlog.write, sha[:7])
                suite = declared["suite"]
                cap = _suite.suite_cap(length)
                nlog.write("the suite's cap: %d s (its measured length: %s)" % (cap, length or "none yet"))
                t1 = time.time()
                r = rig_runs.run([PY, *suite.split(), "--timeout", str(cap)], str(wt), kid_env, cap + SUITE_GRACE)
                res["suite_secs"] = suite_length((r.stdout or "") + (r.stderr or ""), time.time() - t1, length)
                ran = rigs_red + [("the suite", r)]
                for cmd in declared["nightly"]:                        # the harnesses beside the suite: each its own verdict, red when any is
                    ran.append((cmd, rig_runs.run([PY, *cmd.split()], str(wt), kid_env, NIGHTLY_CAP)))
                red = ["%s (exit %d)" % (name, x.returncode) for name, x in ran if x.returncode != 0]
                red += [] if rigs_ok or rigs_red else ["the rigs left files where they stood"]
                res["ok"] = not red
                res["tail"] = (["RED: " + ", ".join(red)] if red else []) + rigs_said + [ln for name, x in ran for ln in command_said(name, x)]   # which command was red is the first thing said
                for ln in res["tail"]:
                    nlog.write("  " + ln)
        except Exception as ex:
            res["tail"] = ["RED: nightly error: %s" % ex]
        res.update(at=now_s(), secs=round(time.time() - t0, 1))
        verdict = "ok" if res["ok"] else res["tail"][0]
        nlog.write("nightly suite %s: %s (%ss)" % (sha[:7], verdict, res["secs"]))
        self.nightly = res
        kept_write(self.nightly_kept, res)
        self.log.write("nightly %s: %s" % (sha[:7], verdict))
        return res

    def behind_now(self):
        return bool(self.head and self.origin and self.head != self.origin)

    def status(self):
        now = time.time()
        g = self.gate.get(self.origin) if self.origin else None
        return {"head": self.head, "head_subject": self.head_subject, "head_when": self.head_when, "follows": self.follow, "origin": self.origin,
                "behind": bool(self.head and self.origin and self.head != self.origin),
                "fetch": {"at": time.strftime("%H:%M:%S", time.localtime(self.fetch_at)) if self.fetch_at else None,
                          "ok_ago_s": round(now - self.fetch_ok_at) if self.fetch_ok_at else None,
                          "error": self.fetch_err, "error_for_s": round(now - self.fetch_err_since) if self.fetch_err_since else None},
                "under_way": self.under_way, "waits": self.versions.waiting if self.versions is not None else None, "gate": g, "pull": self.pull, "rigs": list(GATE_RIGS) if self.gate_cmds is None else ["(rig)"],
                "candidate": self.candidate, "candidate_ahead": self.candidate_ahead,
                "candidate_gate": self.gate.get(self.candidate) if self.candidate else None, "promote": self.promote, "nightly": self.nightly,
                "version": self.versions.status() if self.versions is not None else None}


# ---- notify -----------------------------------------------------------------------------------------------------------------------
OWNER = "the owner"                                   # WHO ACTS ON AN ALERT, a fact of its kind: the owner - a book resumes only on the owner's word
SESSIONS = "the sessions"                             # the sessions do - everything the machine does by itself


class Alert(str):
    """AN ALERT REACHES WHO ACTS ON IT: its words, `to` - who acts on it, OWNER or SESSIONS - a fact of its kind, and `source` - what bore
    it, the one reading whose fact it stands for (the queue's look, the probe, a book...) - both stated where it is born (active_events, the
    probe's events). The notifier says none that does not carry them."""

    def __new__(cls, text, to, source):
        if to not in (OWNER, SESSIONS):
            raise ValueError("an alert reaches the owner or the sessions, not %r" % (to,))
        if not (isinstance(source, str) and source):
            raise ValueError("an alert names the source that bore it, not %r" % (source,))
        a = super().__new__(cls, text)
        a.to = to
        a.source = source
        return a


class Standing(dict):
    """AN ALERT ENDS WHEN ITS FACT IS KNOWN TO HAVE ENDED: the alerts true now, by key, and `unread` - the sources not read since this
    supervisor was born (the queue before its first look, the probe before its first answer or its third silence...). Not known is not
    not so: the notifier keeps what such a source bore, and forgets a key only when the source that bore it has been read without it."""

    def __init__(self, alerts=(), unread=()):
        super().__init__(alerts)
        self.unread = frozenset(unread)

    def add(self, source, alerts):
        """One source's reading: its alerts, each born of it, or None - it has not been read yet."""
        if alerts is None:
            self.unread |= {source}
            return
        for k, a in alerts.items():
            if a.source != source:
                raise ValueError("%r was born of %r, not of the source %r that hands it" % (k, a.source, source))
            self[k] = a

    def merge(self, other):
        self.update(other)
        self.unread |= other.unread


def firewall_command():
    """THE ONE COMMAND THAT CLOSES THIS MACHINE'S PORTS TO OTHER COMPUTERS, for the owner to run as administrator: an inbound block rule for
    every port that answers this computer alone - the gateway's, the supervisor's, the app's - each from its owner. The code never runs
    it: a firewall rule is the owner's setting alone."""
    ports = (brokers.GATEWAY_PORT, paths.SUPERVISOR_PORT, SERVER_PORT)
    return 'New-NetFirewallRule -DisplayName "Orchard: this computer only" -Direction Inbound -Protocol TCP -LocalPort %s -Action Block -Profile Any' % ",".join(str(p_) for p_ in ports)


def gateway_reached_words(words):
    """The alert's words: what reaches the gateway, then what to do - the one command, as administrator - and that it clears by itself."""
    return ("Other computers on this network can reach the signed-in IBKR gateway: %s. The gateway's own settings cannot close its stream; "
            "only this computer's firewall can. Open PowerShell as administrator (right-click Start, then Terminal (Admin)) and run: %s "
            "- this alert then clears by itself within a few minutes." % (words, firewall_command()))


def toast(title, body):
    """THE WINDOWS POP-UP: an alert for the owner on the desktop, no mail account - a notification through Windows' own toast API, from
    Windows PowerShell hidden in the background (nothing to install, no console flashes, never blocks the tick). Returns whether it was
    handed to Windows; not on Windows, False."""
    if os.name != "nt":
        return False
    import base64
    from xml.sax.saxutils import escape
    ps_text = lambda v: escape(str(v)[:300], {'"': "&quot;"}).replace("'", "''")
    script = ("[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]\n"
              "[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]\n"
              "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
              "$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>%s</text><text>%s</text></binding></visual></toast>')\n"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show([Windows.UI.Notifications.ToastNotification]::new($x))\n"
              % (ps_text(title), ps_text(body)))
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode("ascii")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)   # CREATE_NO_WINDOW
        return True
    except Exception:
        return False


class Notifier:
    """One alert per event while it lasts, said to who acts on it (Alert.to): every alert a line of alerts.jsonl (what the waiter wakes
    on) and of supervisor.log; an alert for the owner also pops a Windows notification (toast) and, when a mail account is configured, an
    email. A key is forgotten when the source that bore it has been read and no longer bears it, so its return is said again; a key whose
    source has not been read since this supervisor was born is kept (Standing.unread). No mail config = no email (the status says "not
    configured"); the pop-up needs none."""

    def __init__(self, log, send=None, cfg_path=None, popup=None):
        self.log = log
        self.popup_fn = popup if popup is not None else toast
        self.popped = []
        self.send_fn = send
        self.cfg_path = cfg_path
        self.kept = sup_dir() / "told.json"
        self.notified = kept_read(self.kept, {}, log)   # key -> {at: when it was said, source: what bore it} - KEPT ACROSS THE SUPERVISOR'S RESTARTS, with the source that alone may end it
        self.sent = []

    def config(self):
        p = Path(self.cfg_path) if self.cfg_path else sup_dir() / "notify.json"
        try:
            return fileio.read_json(p) if p.exists() else None
        except Exception:
            return None

    def configured(self):
        return self.send_fn is not None or self.config() is not None

    def sync(self, active):
        if not isinstance(active, Standing):
            raise TypeError("the notifier is handed a Standing - the alerts and the sources not read yet - not %s" % type(active).__name__)
        before = {k: dict(v) for k, v in self.notified.items()}
        for k in list(self.notified):
            if k not in active and self.notified[k]["source"] not in active.unread:
                del self.notified[k]
        for k, text in active.items():
            if not isinstance(text, Alert):
                raise TypeError("an alert is said to who acts on it: %r was born without (Alert)" % (k,))
            if k in self.notified:
                self.notified[k]["source"] = text.source
                continue
            self.notified[k] = {"at": time.time(), "source": text.source}
            self.log.write("alert for %s: %s" % (text.to, k))
            fileio.append_line(alerts_file(), json.dumps({"at": now_s(), "key": k, "to": text.to, "text": str(text)}))
            if text.to == OWNER:
                if self.popup_fn("Orchard: " + k, text):
                    self.popped.append(k)
                self.send("Orchard: " + k, text)
        if self.notified != before:
            kept_write(self.kept, self.notified)

    def send(self, subject, body):
        try:
            if self.send_fn is not None:
                self.send_fn(subject, body)
                self.sent.append(subject)
                return True
            cfg = self.config()
            if not cfg:
                self.log.write("notify (not configured, recorded only): " + subject)
                return False
            import smtplib
            from email.message import EmailMessage
            m = EmailMessage()
            m["Subject"] = subject
            m["From"] = cfg["user"]
            m["To"] = cfg["to"]
            m.set_content(body)
            with smtplib.SMTP(cfg["smtp"], int(cfg.get("port", 587)), timeout=30) as s:
                s.starttls()
                s.login(cfg["user"], cfg["password"])
                s.send_message(m)
            self.sent.append(subject)
            self.log.write("notified: " + subject)
            return True
        except Exception as ex:
            self.log.write("notify FAILED: %s - %s" % (subject, ex))
            return False


def transcripts_of(live):
    """THE APP'S OWN FOLDER FOR THIS PROJECT: where the app writes the transcripts of the sessions run in the checkout `live`, named by its
    path with each character no name holds made '-' (as the app names its folders): the one folder the door reads a review from."""
    return HOME / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(live).resolve()))


def alerts_file():
    """Every alert as it is first said, a line each: what --wait-alert wakes on."""
    return sup_dir() / "alerts.jsonl"


def wait_alert(start=None, every=5.0):
    """AN ALERT REACHES THE SESSION (2026-11-05: a red nightly sat six hours, a stuck script eleven, with nothing telling anyone; 'notify (not configured, recorded only)'): this process does nothing until an
    alert is first said, prints it and exits, and the session that started it in the background is woken by its exit, at no cost until then. Its last line is how to wait again, from where this one stopped, so nothing said between two waits is lost.
    Its file names the session it runs in, as the app tells its processes (CLAUDE_CODE_HOST_SESSION_ID): the session holding the wait is the operations room, the one session a Fable model may message (.claude/hooks/roles.py)."""
    path = alerts_file()
    at = start if start is not None else (path.stat().st_size if path.exists() else 0)
    kept_write(sup_dir() / "alerts.wait", {"proc": procs.said(procs.me()), "since": now_s(), "session": os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")})   # the session the app runs this wait in: the operations room
    while True:
        size = path.stat().st_size if path.exists() else 0
        if size < at:
            at = 0                                     # the file rolled
        if size > at:
            with fileio.open_read(path) as f:              # met as the supervisor rolls it, tried again
                f.seek(at)
                for raw in f.read(size - at).decode("utf-8", "replace").splitlines():
                    a = json.loads(raw)
                    print("ORCHARD ALERT %s: %s" % (a["at"], a["key"]))
                    print(a["text"])
            print("wait again, in the background: %s %s --wait-alert --from %d" % (PY, Path(__file__).resolve(), size), flush=True)
            return
        time.sleep(every)


def set_notify():
    import getpass
    sup_dir().mkdir(parents=True, exist_ok=True)
    cfg = {"smtp": input("smtp host (e.g. smtp.gmail.com): ").strip() or "smtp.gmail.com",
           "port": int(input("smtp port [587]: ").strip() or "587"),
           "user": input("smtp user (the sending address): ").strip(),
           "password": getpass.getpass("smtp password (an app password): "),
           "to": input("send to: ").strip()}
    p = sup_dir() / "notify.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    print("stored in", p)


# ---- the supervisor --------------------------------------------------------------------------------------------------------------
def loaded_files():
    """The files this process has loaded from its checkout, as git names them (relative to the checkout, forward slashes): every module in sys.modules whose
    file lies under the checkout it was loaded from. Derived, never listed."""
    root = ROOT.resolve()
    out = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if not f:
            continue
        try:
            out.add(Path(f).resolve().relative_to(root).as_posix())
        except ValueError:
            continue
    return out


def changed_loaded(changed, loaded):
    """Of the files that differ between two commits, those this process loaded: it is on old code exactly when there is one."""
    return sorted(set(changed) & set(loaded))


def changed_words(files):
    return ", ".join(files[:3]) + ((" and %d more" % (len(files) - 3)) if len(files) > 3 else "")


class Supervisor:
    def __init__(self, live=ROOT, children=None, code=None, notifier=None, port=PORT, server_port=SERVER_PORT, trader=True):
        self.live = Path(live)
        self.log = Log("supervisor")
        self.started = time.time()
        self.pid = os.getpid()
        self.said = procs.said(procs.me())            # this supervisor as its children know it: its pid and its moment (ORCHARD_SUP_PID)
        self.port = port
        self.code = code if code is not None else Code(self.live, self.log, settings.get("UPDATES_FROM", root=self.live))
        if code is None:
            self.code.refresh_heads()                 # a supervisor that MAKES its own code duty reads its checkout's heads here, at its birth; a code duty handed in keeps what its maker gave it
        self.born = self.code.head                    # THE COMMIT THIS PROCESS WAS BORN AT: the head its code duty holds as it is built (none for a duty never read: nothing is then ever marked)
        self.probe = Probe(server_port, answering=lambda: self.code.versions.sha, log=self.log) if children is None else None   # a rig's supervisor, handed its children, asks nothing of a port
        if children is None:
            self.code.versions = Versions(self.live, self.log, self.said, server_port)
            children = default_children(self.live, self.said, self.code.versions.first(self.code.head), server_port, trader)
            self.code.versions.children = children
        self.children = children
        self.notifier = notifier if notifier is not None else Notifier(self.log)
        self.events = []                              # the last 50: {at, key, text}
        self.status = {}
        self.lock = threading.Lock()
        self.code_last = 0.0
        self.code_busy = False
        self.gw_last = 0.0
        self.gateway = None
        self.books = None                             # each book's row as its folder was last read (read_books); None until the first reading
        self.disk = {}
        self.keeper = Keeper(self.log)
        self.judged = None                            # the head whose changed files were last asked of git and met against the files this process loaded
        self.asked = None                             # the read (Code.reads) at which git was last asked: one ask per read at most, so a failing ask is not repeated at every tick
        self.loaded_changed = []                      # the files this process loaded that differ at the checkout's head from the commit it was born at: it runs old code exactly when there is one
        self.reload = None                            # why this supervisor is about to exit 3 for the keeper (a file it loaded changed after a landed pull; a /restart asked)
        self.probe_busy = False
        self.http = None

    def judge_head(self):
        """A process is on old code only when a file it LOADED differs: the head the code duty last read, against the commit this process was born at. One git ask
        per head (the names of the files that differ), met against the files loaded now. An unreadable head or a failing step is no answer: it is said and asked again at the next read of the heads."""
        head = self.code.head
        if not (self.born and head):
            self.loaded_changed = []
            return
        if head == self.born:
            self.judged = None
            self.loaded_changed = []
            return
        if head == self.judged or self.asked == self.code.reads:
            return
        self.asked = self.code.reads
        try:                                          # the ask and the meeting are one step: whatever is raised here is said, and the loop lives (a raise out of tick ends the supervisor and every child under it)
            c, out, err = self.code.git("diff", "--name-only", self.born, head)
            if c != 0:
                raise RuntimeError("git diff exited %d: %s" % (c, err[:200]))
            met = changed_loaded(out.splitlines(), loaded_files())
        except Exception as ex:
            self.loaded_changed = []
            self.log.write("judging the head failed: %s" % ex)
            return
        self.judged = head
        self.loaded_changed = met

    # -- duties
    def _probe_thread(self):
        try:
            self.probe.tick()                          # a probe that cannot run counts itself failing and writes its own line (Probe.tick)
        finally:
            self.probe_busy = False

    def _code_thread(self):
        try:
            if self.code.tick():
                for ch in self.children:
                    ch.resume()
            else:
                self.code.nightly_tick()                 # between gates: the whole suite once per frozen moment
        except Exception as ex:
            self.log.write("code duty failed: %s" % ex)
        finally:
            self.code_busy = False
            self.code_last = time.time()

    def _side_facts(self):
        """The gateway's state and the books' snapshots - facts owned elsewhere, read here for the page."""
        try:
            sys.path.insert(0, str(Path(self.live) / "library"))
            from brokers import session as S                # THE SESSION FACT (2026-09-29): the owner's word, read - the supervisor polls the gateway nowhere
            self.gateway = S.summary(S.read())
        except Exception as ex:
            self.gateway = {"up": False, "authenticated": False, "error": str(ex)[:120]}
        self.books = self.read_books()
        self.disk = disk_line()
        self.keeper.tick(self.disk)

    def read_books(self):
        """Every book's row, read from its folder now; a row that cannot be read says so (status "unreadable"): that book's fact is not known."""
        books = []
        root = paths.books_dir(LOCAL)
        if root.exists():
            for d in sorted(root.iterdir()):
                if not (d / "state.json").exists():
                    continue
                try:
                    books.append(self.book_row(d))
                except Exception as ex:
                    books.append({"name": d.name, "status": "unreadable", "reason": str(ex)[:80]})
        return books

    @staticmethod
    def book_row(d):
        """A BOOK'S ROW, read from its folder `d`: its snapshot's status and reason; a trouble file beside the ledger (trader.trouble) is
        louder than the snapshot - the row is "in trouble" with the file's reason and the KIND the trader wrote where the failure was caught
        (trader.TROUBLE_KINDS), which chooses what the owner is told (what_next)."""
        st = fileio.read_json(d / "state.json")
        st = st.get("state", st) if isinstance(st, dict) and "schema" in st else st   # the snapshot carries its shape (ledger.snapshot, 2026-09-28)
        row = {"name": d.name, "status": st.get("status"), "reason": st.get("reason", ""), "last_t": st.get("last_t"),
               "positions": {k: (v.get("qty") if isinstance(v, dict) else v) for k, v in (st.get("positions") or {}).items()}}
        tp = d / "trouble.json"
        if tp.exists():
            tr = fileio.read_json(tp)
            row["status"] = "in trouble"; row["trouble"] = tr["kind"]; row["reason"] = "%s (since %s)" % (tr.get("reason", ""), tr.get("at", "?"))
        return row

    TROUBLE_NEXT = {                                       # what resumes a book in trouble, by the kind its trouble file says (trader.TROUBLE_KINDS; a halt's is the halt's own line)
        "ledger": "The ledger has a record that does not replay (the line above names it): fix the record or tell Claude - the next round reads it again.",
        "error": ("An error nobody foresaw stopped the book's step (the line above names it): Orchard's own code, or a broker answer it does not know - "
                  "tell Claude. Nothing is halted; the next round asks again."),
    }

    @staticmethod
    def what_next(key, text, trouble=None):
        """THE RUNBOOK LINE (2026-10-02: a halt nobody hears is a halt nobody resolves): what to do about an event, by its
        kind - sent under the event's own words, so the email says what happened and what resumes it. A book in trouble by `trouble`, the
        kind its trouble file says - never by the file merely existing."""
        t = text or ""
        if key.startswith("held "):
            return ("A Fable model reviews that exact commit and runs `python app/review.py accept <sha>` in its own session; or the owner says `land <sha>` "
                    "and the session the owner said it in runs `python app/review.py word <sha>` in that turn. The queue takes it on its next look.")
        if key.startswith("queue ") and key.endswith(" does not apply"):
            return "Rebase that work on origin/main, resolve the files named, prove it again and push it to the same queue branch; the queue takes it once its tip moves."
        if key == "probe failing":
            return "Port 8770 does not answer: read server.log and server.crash.log, the supervisor's line for the server child, and releases.json; the release before it is in .local/supervisor/versions while it soaks."
        if key == "service level missed":
            return "The user's asks are slow: read the [ask] lines over 3 s in server.log for what they spent (cpu, blocked, rest, beside) and what ran beside them; the slowest is named above."
        if key.startswith("landed refusing once "):
            return ("Nothing is held: this version answers. The asks above were refused by it where the version before it answered, and answered when it was "
                    "asked again - a refusal born of another machine at that second, or the code refusing now and then: read their [ask] lines in server.log at the landing's moment.")
        if key.startswith("landing held "):
            return "The version answering stays; this commit does not land. A new commit on candidate replaces it, or POST /retry-landing once what held it has passed."
        if key.startswith("book ") and key.endswith(" in trouble"):
            if trouble == "halt":
                return Supervisor.what_next(key[:-len(" in trouble")] + " halted", text)
            return Supervisor.TROUBLE_NEXT[trouble]
        if key.startswith("book "):
            if t.startswith("broker:"):
                return ("IBKR refused an order (the Books pane shows which): fix the cause, then resume from the pane - at any hour (a next-open "
                        "order is staged until IBKR takes it, outside the session).")
            if t.startswith("positions disagree"):
                return "Compare the ledger with IBKR in the Books pane; record the missed fill or flatten the stray position, then resume from the pane."
            if t.startswith("a short of"):
                return "The account layer flattens the short; resume from the pane once IBKR shows the name flat."
            if t.split(":")[0].endswith(("Error", "Exception")):
                return "A failure in Orchard's own code (the line above): tell Claude - resume only after the fix has landed."
            return "The book's orders contradicted its own state - a defect in Orchard, not the market: tell Claude - resume only after the fix has landed."
        if key.startswith("gate red"):
            return "The commit did not land - the live code is unchanged and keeps running; the gate's lines above name the failing step: fix it and push again (to candidate)."
        if key == "promotion failing":
            return ("The candidate is green but main could not be moved to it (the line above says why): a candidate not built on main is "
                    "rebuilt on main and pushed again; a refused push means GitHub refused the supervisor - check its access. The live code is unchanged.")
        if key.endswith("keeps dying"):
            return "The child's log (the status page) says why; the supervisor starts it again after its pause, and at once when a pull lands."
        if key.endswith("not started"):
            return "Close the process named above (another copy of the child); the supervisor then starts its own."
        if key.startswith("nightly suite red"):
            return ("The live code failed its nightly on the frozen world (the first line above names the command, the lines under it say why): the live code keeps running - "
                    "these are the morning's first work; the next run is at the next frozen moment.")
        if key == "fetch failing":
            return "Nothing new lands while GitHub cannot be reached; the running code is unaffected - check the network."
        if key == "refresh build failing":
            return ("The world is not rebuilt: the version answering reads the facts and the matrix from before the failure. Read refresh.log's "
                    "'refresh build FAILED' lines for the error; a build that ends well clears this.")
        if key == "a served candle is not the vendor's":
            return ("An adjustment stands on a candle it cannot apply to - every chart, map and engine read of the names above is off by the factor "
                    "shown. Read each name's splits in the world's facts (split_moments) against the split feed and the store's closes, and fix where "
                    "the facts are built; the check runs again after every build of the world and clears this when every newest candle is the vendor's.")
        if key == "pull not fast-forward":
            return "The live checkout has local changes: they are never made by hand - restore the files (git checkout) and the pull lands."
        import rounds
        if key.endswith(" failing") and key[:-len(" failing")] in rounds.failing():
            return ("Every round of that loop fails (its log says each, with the traceback's line): the loop goes on and does nothing its rounds do - "
                    "fix the cause and land it; the first round that passes clears this.")
        return "The status page has the details."

    def active_events(self):
        """The conditions that are true right now, by key, each an Alert born with who acts on it - the notifier says each once while it
        lasts, to them. The owner's: a book halted or in trouble (the books resume only on the owner's word); every other kind is the machine's, the sessions'.
        AN ALERT ENDS WHEN ITS FACT IS KNOWN TO HAVE ENDED: every alert is born of one source, and a source not read since this supervisor
        was born hands None - named in the Standing's unread, never taken for a source that bears nothing. Each source becomes known by
        its own first reading: the heads (read at birth) for the kept verdicts, the code duty's first tick for its look at the candidate,
        main, the promotion and the pull, the queue's first look for what it holds, a fetch that answers or one failing past its hour, a
        child's first start or refusal to start, a probe that answers or three that do not, each book's folder read."""
        ev = Standing()
        c = self.code
        now = time.time()

        def kept_verdicts(src):                    # the gates', the versions', the nightly's and the queue's refusals: kept across restarts, judged against the heads
            out = {}
            g = c.gate.get(c.origin) if c.origin else None
            if g and not g["ok"] and c.behind_now():
                out["gate red " + c.origin[:7]] = Alert("\n".join(g["tail"]), SESSIONS, src)
            cg = c.gate.get(c.candidate) if (c.candidate and c.candidate_ahead) else None
            if cg and not cg["ok"]:
                out["gate red " + c.candidate[:7]] = Alert("\n".join(cg["tail"]), SESSIONS, src)
            for name, (tip, files) in c.queue_refused.items():
                out["queue %s does not apply" % name] = Alert("%s (%s) does not apply on main %s: %s" % (name, tip[:7], (c.origin or "?")[:7], ", ".join(files) or "see supervisor.log"), SESSIONS, src)
            if c.versions is not None:
                for sha, h in list(c.versions.held.items()):
                    if sha in (c.candidate, c.origin):
                        out["landing held " + sha[:7]] = Alert(h["why"], SESSIONS, src)
                s = c.versions.refused_once.get(c.versions.sha) if c.versions.sha else None
                if s:
                    out["landed refusing once " + c.versions.sha[:7]] = Alert("\n".join(s["asks"]), SESSIONS, src)
            if c.nightly and not c.nightly.get("ok") and c.nightly.get("sha") == c.head:
                out["nightly suite red " + c.nightly["sha"][:7]] = Alert("\n".join(c.nightly.get("tail") or []), SESSIONS, src)
            return out

        def code_look(src):                        # the door asked of the candidate and of main, the promotion and the pull, at the code duty's last tick
            out = {}
            for where, (sha, why) in list(c.held.items()):
                out["held " + sha[:7]] = Alert("held: %s has no review; a review or the owner's `land %s` opens it (%s/%s: %s)" % (sha[:7], sha[:7], c.follow, where, "; ".join(why)), SESSIONS, src)
            if c.candidate_ahead and c.promote and c.promote.get("sha") == c.candidate and not c.promote["ok"]:
                out["promotion failing"] = Alert(c.promote["text"], SESSIONS, src)
            if c.pull and not c.pull["ok"] and c.behind_now():
                out["pull not fast-forward"] = Alert(c.pull["text"], SESSIONS, src)
            return out

        def queue_look(src):                       # what the queue's last look found held
            return {"held " + tip[:7]: Alert("held: %s has no review; a review or the owner's `land %s` opens it (%s: %s)" % (tip[:7], tip[:7], name, "; ".join(why)), SESSIONS, src)
                    for name, (tip, why) in c.queue_held.items()}

        fetch_long = bool(c.fetch_err_since and now - c.fetch_err_since > FETCH_FAILING_AFTER)
        ev.add("the kept verdicts", kept_verdicts("the kept verdicts") if c.reads > 0 else None)
        ev.add("the code duty's look", code_look("the code duty's look") if c.looked_at is not None else None)
        ev.add("the queue's look", {} if c.follow is None else queue_look("the queue's look") if c.queue_held is not None else None)   # a machine following no remote has no queue: known, and bears nothing
        ev.add("the fetch", {} if c.follow is None else ({"fetch failing": Alert(c.fetch_err or "", SESSIONS, "the fetch")} if fetch_long else {})
               if fetch_long or (c.fetch_at is not None and c.fetch_err_since is None) else None)   # known once a fetch answers, or one has failed past its hour; with no remote, nothing is fetched
        for ch in self.children:
            src = "%s's crashes" % ch.name                                   # kept across restarts (crashes_<name>.json)
            ev.add(src, {"%s keeps dying" % ch.name: Alert("last exit %s" % json.dumps(ch.last), SESSIONS, src)} if ch.paused_until > now else {})
            src = "%s's start" % ch.name                                     # known once it has started or been refused a start since this supervisor was born
            ev.add(src, ({"%s not started" % ch.name: Alert(ch.block_reason, SESSIONS, src)} if ch.block_reason and not ch.alive() else {})
                   if ch.started is not None or ch.block_reason is not None else None)
        if self.probe is not None:
            ev.merge(self.probe.events())
        troubles = {}
        if self.books is None:
            self.books = self.read_books()
        for b in self.books:
            src = "the book %s" % b["name"]
            key = "book %s %s" % (b["name"], b.get("status"))
            if b.get("status") == "unreadable":
                ev.add(src, None)                                            # its folder could not be read: whether it waits for the owner's word is not known
            elif b.get("status") in ("halted", "in trouble"):
                ev.add(src, {key: Alert(b.get("reason", ""), OWNER, src)})   # a book resumes only on the owner's word
                troubles[key] = b.get("trouble")
            else:
                ev.add(src, {})
        import rounds
        oth = (self.gateway or {}).get("others")
        ev.add("the gateway's door", ({"gateway answers other computers": Alert(gateway_reached_words(oth["words"]), OWNER, "the gateway's door")} if oth and oth.get("kept_out") is False else {})
               if self.gateway is not None else None)   # OTHER COMPUTERS CANNOT REACH THE SIGNED-IN GATEWAY when either layer keeps them out (session.others): neither derived is the owner's alert - only the owner's firewall rule closes it - while the fact says so
        import sign_in
        try:
            tried = sign_in.guessing()
            ev.add("the sign-in", {"wrong passwords at the sign-in": Alert("%d wrong passwords were given at the sign-in in the last hour. If that was not you, shut it on this computer: python library/sign_in.py --close" % tried, OWNER, "the sign-in")} if tried else {})
        except (OSError, ValueError):
            ev.add("the sign-in", None)                                      # its record could not be read: whether someone is guessing is not known
        ev.add("the rounds", {"%s failing" % name: Alert(why, SESSIONS, "the rounds") for name, why in rounds.failing().items()})   # A LOOP'S ROUND IS SAID: every looping child's failing round, at once, until one passes (rounds.said)
        import refresh
        why = refresh.failing()
        ev.add("the refresh", {"refresh build failing": Alert(why, SESSIONS, "the refresh")} if why else {})
        why = refresh.newest_wrong()
        ev.add("the served candles", {"a served candle is not the vendor's": Alert(why, SESSIONS, "the served candles")} if why else {})
        if any(ch.name == "backup" for ch in self.children):
            import backup
            why = backup.failing()
            ev.add("the backup", {"backup failing": Alert(why, SESSIONS, "the backup")} if why else {})
        return Standing({k: Alert("%s\n\nWHAT RESUMES IT: %s" % (v, self.what_next(k, v, troubles.get(k))), v.to, v.source) for k, v in ev.items()}, ev.unread)

    def tick(self):
        for ch in list(self.children):
            ch.tick(self.log)
        if self.code.versions is not None:
            self.code.versions.tick()
        if self.probe is not None and not self.probe_busy:
            self.probe_busy = True
            threading.Thread(target=self._probe_thread, name="the probe", daemon=True).start()
        now = time.time()
        if not self.code_busy and now - self.code_last >= FETCH_EVERY:
            self.code_busy = True
            threading.Thread(target=self._code_thread, daemon=True).start()
        if now - self.gw_last >= 15.0:
            self.gw_last = now
            self._side_facts()
        if not self.reload and not self.code_busy:
            self.judge_head()
            if self.loaded_changed:                   # A FILE I LOADED DIFFERS AT THE CHECKOUT'S HEAD (a landed pull): the keeper brings me back on it
                self.reload = "the checkout left the commit I was born at (%s -> %s) and changed files I loaded: %s" % (self.born[:7], self.code.head[:7], changed_words(self.loaded_changed))
        active = self.active_events()
        for k, text in active.items():
            if not any(e["key"] == k for e in self.events[-50:]):
                self.events.append({"at": now_s(), "key": k, "text": text[:400]})
                self.events = self.events[-50:]
        self.notifier.sync(active)
        self.build_status(active)

    def one_line(self):
        """Where things stand, in one line: the code, the gate, the children - what a follower sees the moment it connects."""
        with self.lock:
            st = dict(self.status or {})
        c = st.get("code") or {}; g = c.get("gate") or {}
        u = c.get("under_way")                        # what the code duty is doing now, the fact itself (Code.under_way) - never guessed from the heads
        wt = c.get("waits")                           # a candidate whose world waits (Versions.waiting): which, on what, since when
        gate = ("%s for %s under way since %s%s" % (u["what"], (u.get("sha") or "")[:7], u.get("since"), (" - " + u["said"]) if u.get("said") else "")) if u else ("gate %s: %s" % ((g.get("sha") or "")[:7], "ok" if g.get("ok") else "RED")) if g else "nothing under way"
        gate += (" · %s waits since %s: %s" % ((wt.get("sha") or "")[:7], wt.get("since"), wt.get("why"))) if wt else ""
        kids = ", ".join("%s %s" % (k["name"], "up" if k.get("alive") else ("blocked" if k.get("blocked") else "down")) for k in st.get("children") or [])
        gw = st.get("gateway") or {}
        dk = st.get("disk") or {}
        disk = ("disk %.0f GB free (the keeper makes room under %s), %.1f GB of world files no release reads" % (dk["free"] / 1e9, "no laying yet" if dk.get("need") is None else "%.1f GB, the last laying's" % (dk["need"] / 1e9), dk["held"] / 1e9)) if "free" in dk else ("disk: %s" % dk.get("error", "not read yet"))
        return trader_phrase(st.get("trader")) + " · " + disk + " · " + "code %s%s · %s · children: %s · gateway %s · books %s" % ((c.get("head") or "?")[:7], (" (%s %s ahead)" % (c.get("follows"), (c.get("origin") or "")[:7])) if c.get("origin") and c.get("origin") != c.get("head") else "" if c.get("follows") else " (follows no remote)", gate, kids or "none",
                                                                          gw.get("word") or "?", ", ".join("%s %s" % (b["name"], b.get("status")) for b in st.get("books") or []) or "none")

    def build_status(self, active):
        st = {"now": now_s(), "host": socket.gethostname(),
              "supervisor": {"pid": self.pid, "port": self.port, "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
                             "uptime_s": round(time.time() - self.started), "born": self.born, "loaded_files_changed": list(self.loaded_changed), "live": str(self.live)},
              "code": self.code.status(), "children": [ch.status() for ch in self.children],
              "experience": {"probe": self.probe.last, "service_level": self.probe.service_level(), "standing": self.probe.standing} if self.probe is not None else None, "gateway": self.gateway, "books": self.books, "trader": trader_round(),
              "notify": {"configured": self.notifier.configured(), "popups": True, "active": sorted(active), "unread": sorted(active.unread),   # the sources not read yet: what they bore is kept as said, neither told again nor forgotten
                         OWNER: [{"key": k, "text": str(t)} for k, t in sorted(active.items()) if t.to == OWNER]},   # the alerts for the owner with their words as they stand: the page's bar (/datastatus) carries these and nothing else
              "events": self.events[-50:], "logs": sorted(log_files()), "disk": self.disk}
        with self.lock:
            self.status = st
        try:
            fileio.write_json(sup_dir() / "status.json", st)
        except Exception:
            pass
        return st

    # -- http
    def serve_http(self):
        sup = self

        class H(asker.Own, BaseHTTPRequestHandler):         # asker.Own: who asks is judged at parse_request, before any route below sees the request
            def log_message(self, *a):
                pass

            def askers(self):                              # every route of the status server: this computer's alone
                return asker.THIS_COMPUTER

            def refusal_said(self, line):                  # a request the door refused: its line in the supervisor's own log, once per peer and rule
                sup.log.write("supervisor: " + line)

            def _send(self, body, ctype="text/plain; charset=utf-8", code=200):
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(u.query)
                if u.path in ("/", "/index.html"):
                    self._send(PAGE, "text/html; charset=utf-8")
                elif u.path == "/status.json":
                    with sup.lock:
                        body = json.dumps(sup.status)
                    self._send(body, "application/json")
                elif u.path == "/stream":                  # SERVER-SENT EVENTS: every log line as it is written (the supervisor's and the gate's; ?logs=all for the children's too), a status line first
                    import queue
                    want = (q.get("logs", ["supervisor,gate"])[0] or "").split(",")
                    sub = subscribe()
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Accel-Buffering", "no")
                        self.end_headers()
                        self.wfile.write(("data: [status] " + sup.one_line() + "\n\n").encode("utf-8")); self.wfile.flush()
                        while True:
                            try:
                                name, line = sub.get(timeout=15)
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n"); self.wfile.flush()
                                continue
                            if "all" in want or name in want:
                                self.wfile.write(("data: [%s] %s\n\n" % (name, line)).encode("utf-8")); self.wfile.flush()
                    except Exception:
                        pass                               # the client went away
                    finally:
                        unsubscribe(sub)
                elif u.path.startswith("/log/"):
                    parts = u.path[5:].split("/")
                    name = parts[0]
                    files = log_files()
                    if name not in files:
                        self._send("no such log: %s (have %s)" % (name, ", ".join(sorted(files))), code=404)
                        return
                    n = 0 if (len(parts) > 1 and parts[1] == "all") else int(q.get("n", ["200"])[0])
                    self._send("\n".join(tail(files[name], n)))
                else:
                    self._send("not found", code=404)

            def do_POST(self):
                u = urllib.parse.urlparse(self.path)
                if u.path == "/restart":                       # asked from the page or a program on this computer: exit 3 at the next tick, the keeper starts the new one
                    sup.reload = "restart asked by %s" % self.client_address[0]
                    sup.log.write("supervisor: " + sup.reload)
                    self._send(json.dumps({"ok": True, "restarting": True}), "application/json")
                elif u.path == "/review":                      # THE DOOR'S ONE WRITER: app/review.py hands a pointer in; its answer is the door's own reading
                    try:
                        handed = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8"))
                        answer = sup.code.take_review(handed)
                    except Exception as ex:
                        answer = {"why": "the pointer could not be read (%s: %s)" % (type(ex).__name__, ex)}
                    self._send(json.dumps(answer), "application/json")
                elif u.path == "/retry-landing":               # what held a version has passed: the next minute's duty warms it again
                    if sup.code.versions is not None:
                        sup.code.versions.held.clear()
                        kept_write(sup.code.versions.held_kept, {})
                    self._send(json.dumps({"ok": True}), "application/json")
                else:
                    self._send("not found", code=404)

        class _Http(ThreadingHTTPServer):
            request_queue_size = socket.SOMAXCONN          # the listen queue at the system's maximum (serve._Server's note, 2026-10-03)
            daemon_threads = True
            listener = asker.PLAIN
        self.http = _Http((settings.get("APP_ADDRESS", root=self.live), self.port), H)   # at the address the machine answers on: this computer only unless its settings say otherwise
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.port = self.http.server_address[1]
        return self.port

    def shutdown(self, keep_server=False):
        for ch in self.children:
            if not (keep_server and ch.name == "server"):
                ch.stop()
        if self.http is not None:
            self.http.shutdown()
        self.log.write("supervisor down")


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>Orchard supervisor</title>
<style>
body{margin:0;background:#0f1216;color:#d7dce2;font:13px/1.45 Segoe UI,system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:14px 16px}
h1{font-size:15px;margin:0 0 10px;color:#9aa3ad;font-weight:600}h1 b{color:#e6e6e6}
h2{font-size:12px;color:#7d8794;margin:16px 0 6px;text-transform:uppercase;letter-spacing:.04em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px}
.card{background:#151a20;border:1px solid #232a33;border-radius:6px;padding:8px 10px}
.k{color:#7d8794}.ok{color:#4cd18a}.bad{color:#ff5c5c;font-weight:600}.warn{color:#ffb454}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:2px 8px 2px 0;vertical-align:top;border-bottom:1px solid #1d232b}th{color:#7d8794;font-weight:500}
pre{background:#0b0e12;border:1px solid #232a33;border-radius:6px;padding:8px;max-height:360px;overflow:auto;font:11.5px/1.35 Consolas,monospace;white-space:pre-wrap;word-break:break-all;margin:0}
.tabs button{background:#20242b;color:#d7dce2;border:1px solid #313842;border-radius:4px;padding:2px 8px;margin:0 4px 6px 0;cursor:pointer;font:inherit}.tabs button.on{border-color:#7ad1ff;color:#7ad1ff}
small{color:#566070}
</style></head><body><main>
<h1><b>Orchard supervisor</b> <span id="hd" class="k"></span> <button id="rs" style="float:right;font:12px Segoe UI;background:#1b1f25;color:#9aa3ad;border:1px solid #2a3038;border-radius:3px;padding:2px 8px;cursor:pointer" title="the supervisor exits and the keeper (launch.bat) starts it again on the code it has; its children restart with it">restart</button></h1>
<div class="grid">
<div class="card"><h2 style="margin-top:0">code</h2><div id="code"></div></div>
<div class="card"><h2 style="margin-top:0">gateway and books</h2><div id="side"></div></div>
</div>
<h2>children</h2><div class="card"><table id="kids"></table></div>
<h2>live</h2><div id="live" class="card" style="max-height:260px;overflow:auto;font:12px Consolas,monospace"></div>
<h2>events</h2><div class="card"><table id="ev"></table></div>
<h2>logs</h2><div class="tabs" id="tabs"></div><pre id="log">(pick a log)</pre>
<small>refreshes every 5 s · /status.json · /log/&lt;name&gt;?n=200 · /log/&lt;name&gt;/all</small>
</main><script>
let cur = "supervisor";
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));   // every word the status page writes is text, in an attribute too
const ago = s => s == null ? "" : (s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min" : s < 172800 ? (s / 3600).toFixed(1) + " h" : Math.round(s / 86400) + " d");
function render(d) {
  const sup = d.supervisor, c = d.code;
  document.getElementById("hd").textContent = d.host + " · " + d.now + " · pid " + sup.pid + " · up " + ago(sup.uptime_s) + (sup.loaded_files_changed.length ? " · files this supervisor loaded changed since its birth commit " + (sup.born || "?").slice(0, 7) + ": " + sup.loaded_files_changed.join(", ") + " - it restarts" : "");
  const g = c.gate, p = c.pull, f = c.fetch;
  document.getElementById("code").innerHTML =
    `<div><span class="k">HEAD</span> <b>${esc((c.head || "?").slice(0, 7))}</b> ${esc(c.head_subject)} <small>${esc(c.head_when)}</small></div>` +
    (c.follows == null ? `<div><span class="k">follows</span> no remote: the code changes only when its owner changes it</div>` :
    `<div><span class="k">${esc(c.follows)}/main</span> ${esc((c.origin || "?").slice(0, 7))} ${c.behind ? '<span class="warn">' + esc(c.follows) + ' is ahead - not landed</span>' : '<span class="ok">in step</span>'}</div>` +
    `<div><span class="k">fetch</span> ${f.error ? '<span class="bad">failing ' + ago(f.error_for_s) + ': ' + esc(f.error) + '</span>' : (f.ok_ago_s == null ? 'not yet' : 'ok ' + ago(f.ok_ago_s) + ' ago')}</div>`) +
    `<div><span class="k">under way</span> ${c.under_way ? '<span class="warn">' + esc(c.under_way.what) + ' for ' + esc((c.under_way.sha || "?").slice(0, 7)) + ' since ' + esc(c.under_way.since) + (c.under_way.said ? ' - ' + esc(c.under_way.said) : '') + '</span>' : 'nothing'}</div>` +
    (c.waits ? `<div><span class="k">waits</span> <span class="warn">${esc((c.waits.sha || "?").slice(0, 7))} since ${esc(c.waits.since)} - ${esc(c.waits.why)}</span></div>` : '') +
    `<div><span class="k">gate</span> ${g ? (g.ok ? '<span class="ok">ok</span>' : '<span class="bad">RED</span>') + ' ' + esc(g.sha.slice(0, 7)) + ' · ' + esc(g.said) + ' · ' + g.secs + ' s · ' + esc(g.at) + (g.ok ? '' : '<pre>' + esc(g.tail.join("\n")) + '</pre>') : 'nothing gated yet'}</div>` +
    `<div><span class="k">last pull</span> ${p ? (p.ok ? '<span class="ok">' : '<span class="bad">') + esc(p.from) + ' → ' + esc(p.to) + ' ' + (p.ok ? 'ok' : 'NOT fast-forward: ' + esc(p.text)) + '</span> ' + esc(p.at) : 'none yet'}</div>` +
    `<div><span class="k">notify</span> ${d.notify.configured ? 'configured' : '<span class="warn">not configured (--set-notify)</span>'}${d.notify.active.length ? ' · active: ' + esc(d.notify.active.join(", ")) : ''}</div>`;
  const gw = d.gateway;
  document.getElementById("side").innerHTML =
    `<div><span class="k">disk</span> ${d.disk && d.disk.free != null ? (d.disk.free / 1e9).toFixed(0) + ' GB free · ' + (d.disk.need == null ? 'no laying yet' : 'the keeper makes room under ' + (d.disk.need / 1e9).toFixed(1) + ' GB, the last laying\'s') + ' · ' + (d.disk.held / 1e9).toFixed(1) + ' GB of world files no release reads' + (d.disk.files && d.disk.files.length ? ' <small>' + esc(d.disk.files.join(", ")) + '</small>' : '') : esc((d.disk || {}).error || 'not read yet')}</div>` +
    `<div><span class="k">IBKR session</span> ${gw ? '<span class="' + (gw.authenticated ? 'ok' : (gw.up ? 'warn' : 'bad')) + '">' + esc(gw.word || '?') + '</span>' + (gw.error ? ' ' + esc(gw.error) : '') : '?'}</div>` +
    (gw && gw.owner && gw.others ? `<div><span class="k">IBKR gateway</span> <span class="${gw.others.kept_out === true ? 'ok' : (gw.others.kept_out === false ? 'bad' : 'warn')}">other computers ${gw.others.kept_out === true ? 'kept out' : (gw.others.kept_out === false ? 'NOT kept out' : 'kept out? not known yet')}: ${esc(gw.others.words)}</span></div>` : '') +
    `<div><span class="k">trader</span> ${d.trader ? ((d.trader.stale ? '<span class="bad">SILENT - last round ' : '<span class="ok">round ') + esc(d.trader.phase) + ' ' + ago(d.trader.age_s) + ' ago</span> · ' + esc(d.trader.t || '-') + ' · ' + esc(Object.entries(d.trader.books || {}).filter(([k, v]) => !k.endsWith(':sync') || v).map(([k, v]) => k + ' ' + v).join(', ') || 'nothing to say')) : '<span class="warn">no round yet</span>'}</div>` +
    (d.books || []).map(b => `<div><span class="k">book</span> <b>${esc(b.name)}</b> <span class="${b.status === 'running' ? 'ok' : (b.status === 'halted' ? 'bad' : 'warn')}">${esc(b.status)}</span>${b.reason ? ' ' + esc(b.reason) : ''} · through ${esc(b.last_t || '?')} · ${Object.keys(b.positions || {}).length ? Object.entries(b.positions).map(([k, v]) => esc(k) + ' ' + esc(v)).join(", ") : 'flat'}</div>`).join("");
  document.getElementById("kids").innerHTML = "<tr><th>child</th><th>state</th><th>pid</th><th>up</th><th>restarts</th><th>last exit</th></tr>" + d.children.map(k =>
    `<tr><td><b>${esc(k.name)}</b></td><td>${k.alive ? '<span class="ok">running</span>' : (k.paused_s ? '<span class="bad">paused ' + ago(k.paused_s) + ' (crash storm)</span>' : (k.blocked ? '<span class="bad">waiting: ' + esc(k.blocked) + '</span>' : '<span class="warn">starting</span>'))}</td><td>${esc(k.pid)}</td><td>${ago(k.uptime_s)}</td><td>${k.restarts}</td><td>${k.last_exit ? esc(k.last_exit.kind) + ' code ' + esc(k.last_exit.code) + ' at ' + esc(k.last_exit.at) + ' after ' + ago(k.last_exit.after_s) : ''}</td></tr>`).join("");
  document.getElementById("ev").innerHTML = (d.events.length ? "" : "<tr><td class='k'>none</td></tr>") + d.events.slice().reverse().map(e => `<tr><td>${esc(e.at)}</td><td><b>${esc(e.key)}</b></td><td>${esc(e.text)}</td></tr>`).join("");
  const tabs = document.getElementById("tabs");
  if (!tabs.children.length) { d.logs.forEach(n => { const b = document.createElement("button"); b.textContent = n; b.onclick = () => { cur = n; pick(); }; tabs.appendChild(b); }); }
  Array.from(tabs.children).forEach(b => b.classList.toggle("on", b.textContent === cur));
}
function pick() { fetch("/log/" + cur + "?n=120").then(r => r.text()).then(t => { const el = document.getElementById("log"); el.textContent = t || "(empty)"; el.scrollTop = el.scrollHeight; }); }
document.getElementById("rs").onclick = () => { if (confirm("restart the supervisor and its children?")) { fetch("/restart", { method: "POST" }); } };
(function follow() { const box = document.getElementById("live"); if (!box || !window.EventSource) { return; } let es = null;
  const open = () => { es = new EventSource("/stream"); es.onmessage = e => { const d = document.createElement("div"); d.textContent = e.data; box.prepend(d); while (box.children.length > 200) { box.lastChild.remove(); } };
    es.onerror = () => { es.close(); const d = document.createElement("div"); d.textContent = "… stream lost (the supervisor restarting?) - reconnecting"; box.prepend(d); setTimeout(open, 3000); }; };
  open(); })();
function poll() { fetch("/status.json").then(r => r.json()).then(d => { render(d); pick(); }).catch(() => { document.getElementById("hd").textContent = "not answering"; }); }
poll(); setInterval(poll, 5000);
</script></body></html>"""


# ---- install, run -----------------------------------------------------------------------------------------------------------------
def install_service():
    """One shortcut in the user's Startup folder, a normal window: launch.bat. The old trader and server shortcuts (each process
    starting itself) are removed. Idempotent, says what it wrote."""
    startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    for old in ("Orchard trader", "Orchard server"):
        p = startup / (old + ".lnk")
        if p.exists():
            p.unlink()
            print("removed", p)
    lnk = startup / "Orchard supervisor.lnk"
    bat = ROOT / "app" / "launch.bat"                          # ONE CONSOLE FOR EVERYTHING (2026-09-27): one command prompt runs Orchard, started by the launch script
    ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut('%s'); $s.TargetPath = '%s'; $s.WorkingDirectory = '%s'; "
          "$s.WindowStyle = 1; $s.Description = 'Orchard: the supervisor at logon (http://localhost:%d/)'; $s.Save()") % (lnk, bat, ROOT, PORT)   # a normal window: Orchard's one console visible at logon
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True)
    print("Orchard supervisor ->", lnk if lnk.exists() else "FAILED: " + (r.stderr or r.stdout).strip()[:200])


def provision(log):
    """app/provision.py at every start: its words on this console, where the person who started it looks, and in the provision log, as they come.
    A few seconds once everything is there; the first time, minutes, and it says so. -> True when it is ready, False when it stopped (said)."""
    plog = Log("provision")
    p = subprocess.Popen([PY, str(ROOT / "app" / "provision.py"), "--install"], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for ln in p.stdout:
        plog.write(ln.rstrip())
        if sys.stdout is not None:                                      # under pythonw there is no console at all
            print(ln.rstrip(), flush=True)
    code = p.wait()
    plog.write("provision -> exit %d" % code)
    if code != 0:
        log.write("provision stopped (exit %d): the start stops here" % code)
    return code == 0


def follow():
    """Print this machine's supervisor's stream on this console as it happens, reconnecting across its restarts (Ctrl-C ends)."""
    import urllib.request
    url = "http://127.0.0.1:%d/stream" % PORT
    while True:
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                print("-- following %s" % url, flush=True)
                for raw in r:
                    ln = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if ln.startswith("data: "):
                        print(ln[6:], flush=True)
        except KeyboardInterrupt:
            return
        except Exception as ex:
            print("-- %s not answering (%s) - again in 3 s" % (url, str(ex)[:80]), flush=True)
            time.sleep(3.0)


def stop():
    """End the running supervisor and everything under it (there is no window to close): the pid file names it."""
    pidf = sup_dir() / "supervisor.pid"
    try:
        who = procs.heard(fileio.read_text(pidf))
    except OSError:
        print("no supervisor pid file at", pidf); return
    if not procs.running(who):
        print("the supervisor the pid file names is not running: %s" % fileio.read_text(pidf).strip()); return
    (sup_dir() / "stop").write_text("stop asked %s" % time.strftime("%Y-%m-%d %H:%M:%S"))   # the keeper's sign to end its loop
    procs.kill_tree(who)
    print("stopped the supervisor (pid %d) and its children" % who.pid)


def holders(port):
    """WHO HOLDS THE SUPERVISOR'S PORT, from the machine's own table of listeners (procs.port_owners) - one supervisor per machine, whatever
    checkout or state folder it was started from: each other process listening there, said as 'pid N, born <moment>, command: <its command
    line>'. [] when the port is free (or held by this process alone)."""
    out = []
    for p_ in procs.port_owners(port):
        if p_ == procs.me():
            continue
        out.append("pid %d, born %s, command: %s" % (p_.pid, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(procs.born_at(p_))), procs.command(p_) or "(not readable)"))
    return out


def opens_at(listen, port):
    """The address of a page that opens: at every address (the unspecified one) the machine's name, which opens from its network too; else the address it listens at."""
    return "http://%s:%d/" % (socket.gethostname() if ipaddress.ip_address(listen).is_unspecified else listen, port)


def run(port=PORT, server_port=SERVER_PORT, trader=True):
    held = holders(port)                                                 # A SECOND SUPERVISOR CANNOT START: asked before anything is written or started
    if held:
        line = "refused, nothing started: port %d is held - one supervisor per machine; close it first: %s" % (port, "; ".join(held))
        print(line, file=sys.stderr, flush=True)
        sys.exit(2)
    sup_dir().mkdir(parents=True, exist_ok=True)
    pidf = sup_dir() / "supervisor.pid"
    pidf.write_text(procs.said(procs.me()))
    if not provision(Log("supervisor")):                                 # the venv holds what the code needs before anything starts, or nothing starts
        sys.exit(HALT_EXIT)
    sup = Supervisor(port=port, server_port=server_port, trader=trader)
    sup.code.refresh_heads()
    sup.serve_http()
    line = "supervisor up (pid %d, code %s, status %s, children: %s)" % (os.getpid(), (sup.code.head or "?")[:7], opens_at(settings.get("APP_ADDRESS"), sup.port), ", ".join(c.name for c in sup.children))
    sup.log.write(line)
    if sys.stdout is not None:                                          # under pythonw there is no console at all
        print(line, flush=True)
    code = 0
    try:
        while True:
            sup.tick()
            if sup.reload:
                sup.log.write("supervisor: %s - exiting %d for the keeper to start me again" % (sup.reload, RELOAD_EXIT))
                code = RELOAD_EXIT
                break
            time.sleep(2.0)
    except KeyboardInterrupt:
        sup.log.write("stopping (Ctrl-C)")
        (sup_dir() / "stop").write_text("Ctrl-C %s" % time.strftime("%Y-%m-%d %H:%M:%S"))   # a person at the console: the keeper ends its loop
    finally:
        sup.shutdown(keep_server=code == RELOAD_EXIT)      # this supervisor coming back: the server the user reads stays, and the next one finds it (releases.json)
    sys.exit(code)


# ---- rigs ---------------------------------------------------------------------------------------------------------------------------
def _asked_rig(check):
    """THE SUPERVISOR RUNS ONLY WHEN ASKED TO RUN; A SECOND ONE CANNOT START. The table read for every word it knows and every one it does not;
    the reading before it reproduced in a stand-in (each mode tested by `in`, the run when none matched); each starter's own words read through
    the table; --run against a port another process holds, its start points (provision, the Supervisor) replaced by stand-ins that say they
    were reached - nothing real can start here, whatever the code under test does. The rig's LOCAL is its own temp folder."""
    import io
    import contextlib

    def reading(argv):
        try:
            return modes.read(argv, MODES)
        except modes.Refused as r:
            return "refused: %s" % r
    old = lambda argv: next((m for m in MODES if m in argv), "--run")
    fell = (["--bogus"], ["--rnu"], ["—run"], ["x"], [])
    refused_ = fell + (["--run", "--no-trade"], ["--selftest", "--port", "1"], ["--run", "--selftest"], ["--set-dev", "none"], ["--run", "--port", "x"])
    check("THE SUPERVISOR RUNS ONLY WHEN ASKED TO RUN: an unknown word, a mangled flag, a stray character, no word at all, an option of another mode, two modes, "
          "a retired word with its whole sentence (--set-dev: the dev server is retired) - each refused and named; the reading before started the real run on the first five",
          all(str(reading(a)).startswith("refused") for a in refused_) and all(old(a) == "--run" for a in fell)
          and "'--bogus'" in reading(["--bogus"]) and "'--set-dev' is not a word it knows" in reading(["--set-dev", "none"]) and "'--no-trade' is not a word --run knows" in reading(["--run", "--no-trade"]),
          [(a, reading(a)) for a in refused_ if not str(reading(a)).startswith("refused")])
    check("...and every word it knows reads to its mode and options: the run with its own, the gate's list, the alert wait from a line, the follow (this machine's own: no host)",
          reading(["--run"]) == ("--run", {}) and reading(["--run", "--port", "8701", "--server-port", "8771", "--no-trader"]) == ("--run", {"--port": 8701, "--server-port": 8771, "--no-trader": True})
          and reading(["--gate-list"]) == ("--gate-list", {}) and reading(["--wait-alert", "--from", "12"]) == ("--wait-alert", {"--from": 12})
          and reading(["--follow"]) == ("--follow", {}) and str(reading(["--follow", "h"])).startswith("refused"))
    bat = [ln for ln in (ROOT / "app" / "launch.bat").read_text(encoding="ascii").splitlines() if "supervisor.py" in ln and not ln.lstrip().upper().startswith("REM")]
    check("EVERY STARTER SAYS A WORD THE TABLE KNOWS: the keeper's line (launch.bat) reads to --run; the alert wait and the gate's ask read to theirs (the wait's line in its hook is the roles guard's rig's to hold)",
          len(bat) == 1 and reading(bat[0].split('"app\\supervisor.py"', 1)[1].split()) == ("--run", {})
          and reading(["--wait-alert"])[0] == "--wait-alert" and reading(["--gate-list"])[0] == "--gate-list", bat)
    holder = subprocess.Popen([sys.executable, "-c", "import os, socket, time; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1); print(s.getsockname()[1], os.getpid(), flush=True); time.sleep(120)",
                               "a-supervisor-already-here"], stdout=subprocess.PIPE, text=True)
    hp = procs.of(holder.pid)                                            # what was started (a venv's python.exe is a launcher: the listener may be its child)
    hport, lpid = (int(x) for x in holder.stdout.readline().split())
    reached = []

    class _Reached(Exception):
        pass

    def _provision(log):
        reached.append("provision")
        raise _Reached()

    def _supervisor(*a, **k):
        reached.append("Supervisor")
        raise _Reached()

    def ran(port_):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                run(port=port_, server_port=a_port(), trader=False)
                code = None
            except SystemExit as ex:
                code = ex.code
            except _Reached:
                code = "reached"
        return code, err.getvalue()
    g = globals()
    was = g["provision"], g["Supervisor"]
    g["provision"], g["Supervisor"] = _provision, _supervisor
    try:
        held_code, held_said = ran(hport)
        held_reached = list(reached)
        procs.kill_tree(hp)
        holder.wait(30)
        free_code, _free_said = ran(hport)
    finally:
        g["provision"], g["Supervisor"] = was
        procs.kill_tree(hp)
    check("A SECOND SUPERVISOR CANNOT START: while another process listens on its port, --run refuses before anything starts (exit 2) and says who - its pid, birth and command",
          held_code == 2 and held_reached == [] and ("pid %d, born " % lpid) in held_said and "a-supervisor-already-here" in held_said, (held_code, held_reached, held_said[-300:]))
    check("...and with the port free, it goes on to its start (the stand-in reached): the refusal is the holder's, not every start's", free_code == "reached" and reached[-1:] == ["provision"], (free_code, reached))
    g["provision"], g["Supervisor"] = (lambda log: reached.append("provision stopped") or False), _supervisor
    try:
        stopped_code, _stopped_said = ran(a_port())
    finally:
        g["provision"], g["Supervisor"] = was
    check("A PROVISION THAT STOPPED ENDS THE START: --run exits HALT_EXIT, the keeper's word to wait for the person, and nothing else is started",
          stopped_code == HALT_EXIT and reached[-1:] == ["provision stopped"], (stopped_code, reached))
    _keeper_rig(check, (ROOT / "app" / "launch.bat").read_bytes())


KEEPER_READS_ON_AT = 1321      # the byte where every keeper running on this machine reads its file on when its supervisor exits: the line after the supervisor's


def _keeper_rig(check, bat):
    """THE RUNNING KEEPER READS ITS FILE ON FROM A BYTE OFFSET (app/launch.bat): cmd reads a batch file a line at a time from where it left off,
    so a keeper running when a landing replaces its file goes on in the new file at the byte after its supervisor's line - measured with copies
    and stand-ins on 2026-12-17: a file whose bytes before that line are the old count goes on correctly through an exit 3, another exit, an
    exit 4 and a stop; one 12 bytes shorter read the rest of a line as a command, never set the exit code and did not halt on 4. So: that line
    ends at KEEPER_READS_ON_AT; the labels a keeper jumps to stand; the codes it reads are the supervisor's; CRLF and ASCII."""
    text = bat.decode("ascii")
    run_line = b'"app\\supervisor.py" --run\r\n'
    at = bat.find(run_line)
    labels = {ln[1:].strip().lower() for ln in text.split("\r\n") if ln.startswith(":")}
    check("THE RUNNING KEEPER GOES ON IN THE NEW FILE: launch.bat's line after the supervisor's starts at byte %d, where every running keeper reads on" % KEEPER_READS_ON_AT,
          at > 0 and at + len(run_line) == KEEPER_READS_ON_AT, at + len(run_line))
    check("...every label a keeper jumps to stands (again, end, and the new file's own), its endings are CRLF and its bytes ASCII",
          {"again", "end", "whole", "make", "nopython", "halt"} <= labels and text.count("\n") == text.count("\r\n") and "\r" not in text.replace("\r\n", ""), labels)
    check("...and the codes it reads are the supervisor's: RELOAD_EXIT starts it again at once, HALT_EXIT waits",
          ('if "%%CODE%%"=="%d" goto again' % RELOAD_EXIT) in text and ('if "%%CODE%%"=="%d" goto halt' % HALT_EXIT) in text)


def _stood(py, kid_env):
    """A stand-in started with a child's environment, as the supervisor builds it: it loads env, which takes the standing the environment names or refuses it,
    and says the standing the system reads back (env.standing_of) - the child's class as env itself knows it, never a name the supervisor binds."""
    r = subprocess.run([py, "-c", "import sys; sys.path.insert(0, %r); import env; print(env.standing_of(*env.standing_read()))" % str(ROOT / "library")],
                       cwd=str(ROOT), env=kid_env, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return "refused: " + (r.stderr or r.stdout or "").strip()[-200:]
    return r.stdout.strip()


def _granted(py, kid_env):
    """A stand-in started with an environment: it loads paths, which reads the process's grant at its birth (paths.grant), and says the words it
    holds and its kept root, read back from the real process -> "words|kept root" ("-" for no words)."""
    r = subprocess.run([py, "-c", "import sys; sys.path.insert(0, %r); import paths; print(','.join(sorted(paths.grant())) or '-', paths.KEPT, sep='|')" % str(ROOT / "library")],
                       cwd=str(ROOT), env=kid_env, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return "refused: " + (r.stderr or r.stdout or "").strip()[-200:]
    return r.stdout.strip()


def _probe_rig(check, tmp):
    """The probe in turn over what the user can load, the alert after three silences, and the service level read from the server's minutes."""
    R = landing.Reply                                  # every hand-made answer is the ask's own kind: no rig hands a shape the real ask does not have
    asked, answers = [], iter([R(secs=0.4, status=200, code="c1", made="0"), R(secs=0.0, status=0), R(secs=0.0, status=0), R(secs=0.0, status=502), R(secs=0.3, status=200, code="c1", made="0", refused=1)])
    p = Probe(front=1, ask=lambda path: (asked.append(path), next(answers))[1], things=[("mix", "a", "/backtest?a&W=126"), ("menu", "b", "/saved")], slo=tmp / "slo_none.jsonl", kept=tmp / "slo_kept_p.json")
    for k_ in range(4):
        p.tick(now=1000.0 + k_ * PROBE_EVERY)
    check("THE PROBE asks the things the user can load in turn through the user's port, each exactly as the page asks it (nothing asked under a made-up key), and three running with no answer or a server's failure are an alert",
          asked[:2] == ["/backtest?a&W=126", "/saved"] and "probe failing" in p.events(now=0.0), asked)
    p.tick(now=1000.0 + 4 * PROBE_EVERY)
    last_line = json.loads((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    check("...and one answer ends it; its line records the parts the reply refuses, as the judge reads them",
          "probe failing" not in p.events(now=0.0) and len((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()) >= 5 and last_line["status"] == 200 and last_line["refused"] == 1, last_line)

    def raises(path):
        raise ValueError("the reply has another shape")
    pr = Probe(front=1, ask=raises, things=[("menu", "b", "/saved")], slo=tmp / "slo_none.jsonl", kept=tmp / "slo_kept_pr.json")
    for k_ in range(3):
        pr.tick(now=5000.0 + k_ * PROBE_EVERY)
    raised_line = json.loads((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    check("A PROBE THAT CANNOT RUN IS A FAILING PROBE: an ask that raises three times running is the alert, each tick's line holding why",
          "probe failing" in pr.events(now=0.0) and pr.failing == 3 and "the reply has another shape" in raised_line.get("error", ""), (pr.failing, raised_line))
    was_load, asked_l = landing.what_the_user_can_load, []

    def unreadable():
        raise OSError("the saved strategies could not be read")
    landing.what_the_user_can_load = unreadable
    try:
        pl = Probe(front=1, ask=lambda path: (asked_l.append(path), R(secs=0.1, status=200, code="c1"))[1], slo=tmp / "slo_none.jsonl", kept=tmp / "slo_kept_pl.json")
        for k_ in range(3):
            pl.tick(now=7000.0 + k_ * PROBE_EVERY)
    finally:
        landing.what_the_user_can_load = was_load
    list_line = json.loads((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    check("...A LIST THE USER CAN LOAD THAT CANNOT BE READ is the probe unable to run: nothing asked in its place, counted three times running into the alert, its line naming why",
          not asked_l and pl.failing == 3 and "probe failing" in pl.events(now=0.0) and "could not be read" in list_line.get("error", ""), (asked_l, pl.failing, list_line))
    pe = Probe(front=1, ask=lambda path: (asked_l.append(path), R(secs=0.1, status=200, code="c1"))[1], things=[], slo=tmp / "slo_none.jsonl", kept=tmp / "slo_kept_pe.json")
    pe.tick(now=8000.0)
    empty_line = json.loads((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    check("...AN EMPTY LIST raises in its own words: nothing asked, counted failing",
          not asked_l and pe.failing == 1 and "holds nothing" in empty_line.get("error", ""), empty_line)
    slo = tmp / "slo_rig.jsonl"
    now = 2_000_000.0
    fixed, now_on = "a" * 40, "b" * 40
    lines = [{"minute": now - 600, "code": now_on, "asks": 100, "over": 2, "slowest": 7.5, "path": "/backtest?x", "routes": {"/backtest": [100, 2, 7.5]}},
             {"minute": now - 7200, "code": now_on, "asks": 500, "over": 400, "slowest": 30.0, "path": "/old", "routes": {"/old": [500, 400, 30.0]}},
             {"minute": now - 1800, "code": fixed, "asks": 40, "over": 10, "slowest": 16.9, "path": "/books", "routes": {"/books": [40, 10, 16.9]}},
             {"minute": now, "code": now_on, "asks": 9, "over": 9, "slowest": 60.0, "path": "/later", "routes": {"/later": [9, 9, 60.0]}}]
    slo.write_text("\n" + "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    answering = [now_on]
    q = Probe(front=1, ask=lambda path: R(secs=0.1, status=200, code="c1", made="0"), things=[], answering=lambda: answering[0], slo=slo, kept=tmp / "slo_kept_q.json")
    sl = q.service_level(now=now)
    check("THE SERVICE LEVEL is the user's asks of the hour before now served by the release answering, by route too: an older hour no part of it, nor the release before it within the hour, nor a minute not yet ended",
          (sl["asks"], sl["over"], sl["slowest"], sl["path"], sl["release"], sl["routes"]) == (100, 2, 7.5, "/backtest?x", now_on, {"/backtest": [100, 2, 7.5]}), sl)
    said = q.events(now=now).get("service level missed", "")
    check("...and more than one in a hundred over the standard is an alert, naming the slowest and the release", "/backtest?x" in said and "bbbbbbb" in said, said)
    lines[0].update(over=1, slowest=4.0, routes={"/backtest": [100, 1, 4.0]})
    slo.write_text("\n" + "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    check("...one in a hundred raises none, but the alert standing stays while its release's hour still holds an ask over the standard, in its words as they stand",
          "1 of the user's 100 asks" in q.events(now=now).get("service level missed", ""), q.events(now=now))
    lines[0].update(over=0, slowest=2.0, routes={"/backtest": [100, 0, 2.0]})
    slo.write_text("\n" + "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    check("...and an hour of the release that raised it holding no ask over the standard ends it", "service level missed" not in q.events(now=now))
    answering[0] = None
    check("...none answering, nothing judged", q.service_level(now=now)["asks"] == 0 and "service level missed" not in q.events(now=now))
    # A DAY REPLAYED (an invented day, made here: the shape of a slow route the probe once let stand): five releases landing one after another,
    # each minute's asks of the server named by the release its process ran, the route of its slowest ask carrying the asks over the standard; the
    # release answering by the moments each landed. /books stands 17 s on the third from 09:56, still 16.9 s on the fourth at 10:50, and 0.27 s
    # on the fifth from 11:07. Its own asks count: the third's reach 20 in an hour only at 10:01.
    import datetime as _dt
    at = lambda hms: float(_dt.datetime.strptime("2026-01-05 " + hms, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_dt.timezone.utc).timestamp())
    codes = {k * 7: k * 40 for k in "12345"}
    day = []

    def asked(hm, code, routes):
        slow = max(routes.items(), key=lambda kv: kv[1][2])
        day.append({"minute": at(hm + ":00"), "pid": 4242, "code": codes[code * 7], "asks": sum(v[0] for v in routes.values()), "over": sum(v[1] for v in routes.values()),
                    "slowest": slow[1][2], "path": slow[0], "routes": {k_: list(v) for k_, v in routes.items()}})
    for k in range(2, 7):
        asked("09:%02d" % k, "1", {"/chart": (1, 0, 0.4)})
    for k in range(11, 19):
        asked("09:%02d" % k, "2", {"/map": (1, 0, 0.6)})
    for k in range(21, 56, 5):
        asked("09:%02d" % k, "3", {"/chart": (1, 0, 0.5)})
    for k in range(56, 91):
        asked("%02d:%02d" % (9 + k // 60, k % 60), "3", {"/chart": (1, 0, 0.5), "/books": (2, 2, 17.0 + (k % 7) / 10)})
    for k in range(41, 59):
        asked("10:%02d" % k, "4", {"/books": (1, 1, 16.9)} if k == 50 else {"/chart": (1, 0, 0.4)})
    asked("11:07", "5", {"/books": (2, 0, 0.27), "/chart": (1, 0, 0.3)})
    for k in range(10, 59, 4):
        asked("11:%02d" % k, "5", {"/chart": (1, 0, 0.3)})
    replay = tmp / "slo_day.jsonl"
    replay.write_text("\n" + "\n".join(json.dumps(x) for x in day) + "\n", encoding="utf-8")
    landed = [(at("08:50:00"), codes["1111111"]), (at("09:10:30"), codes["2222222"]), (at("09:20:15"), codes["3333333"]), (at("10:40:08"), codes["4444444"]), (at("11:07:17"), codes["5555555"])]
    clock = [0.0]
    on = lambda: [c for t_, c in landed if t_ <= clock[0]][-1]
    kept_replay = tmp / "slo_kept_replay.json"
    r = Probe(front=1, ask=lambda path: R(secs=0.1, status=200, code="c1", made="0"), things=[], answering=on, slo=replay, kept=kept_replay)
    moments = sorted({at("09:01:00") + 60 * k for k in range(180)} | {at("10:40:08"), at("11:07:17"), at("11:47:18")})
    seen, restarted = {}, None
    for t_ in moments:
        clock[0] = t_
        if t_ == at("10:45:00"):                                     # the supervisor restarted while the alert is held: a new probe, the same kept file
            r = Probe(front=1, ask=lambda path: R(secs=0.1, status=200, code="c1", made="0"), things=[], answering=on, slo=replay, kept=kept_replay)
            restarted = r.standing
        seen[t_] = r.events(now=t_).get("service level missed")
    raised = min(t_ for t_ in moments if seen[t_])
    held = [t_ for t_ in moments if at("10:40:08") <= t_ < at("11:08:00")]
    after = [t_ for t_ in moments if t_ >= at("11:08:00")]
    check("A DAY REPLAYED: RAISED at 10:01 from the third release's own asks (/books), and not a minute before",
          raised == at("10:01:00") and "/books" in seen[raised] and codes["3333333"][:7] in seen[raised], (raised, seen.get(raised)))
    check("...HELD THROUGH the fourth (landed 10:40:08 with no asks; /books still 16.9 s at 10:50), saying so, and through a restart of the supervisor",
          all(seen[t_] and "held" in seen[t_] for t_ in held) and bool(restarted) and restarted.get("route") == "/books", [(t_, (seen[t_] or "")[-90:]) for t_ in held[:3]])
    check("...CLEARED once the fifth's first minute serving /books within the standard (11:07) has ended, and calm after it - at 11:47:18 too, where a rolling hour over two releases would alert on 10:50's ask",
          not any(seen[t_] for t_ in after) and seen[at("11:47:18")] is None and not (kept_replay.read_text(encoding="utf-8") if kept_replay.exists() else "").strip("{} \n"), [(t_, seen[t_]) for t_ in after if seen[t_]][:3])


def _ends_rig(check, tmp, slog):
    """AN ALERT ENDS WHEN ITS FACT IS KNOWN TO HAVE ENDED. (a) A supervisor born with alerts already said (the told file holds their keys):
    before each source's first reading nothing of it is said and nothing forgotten; after it, what still stands is not said again, what
    ended is forgotten and its return said - the queue's look, the code duty's look, the fetch, the probe, a child's start, a book.
    (b) The service level over a run of minutes: one slow ask is told once while the hour's count rises through a hundred and falls back;
    a second after the first has left the hour is told again; an hour holding no ask over the standard ends it. (c) The owner's alert across a
    restart: a halted book standing at birth is not popped again; an unreadable book's folder ends nothing; a new halt pops once."""
    said = lambda: [json.loads(x)["key"] for x in alerts_file().read_text(encoding="utf-8").splitlines()] if alerts_file().exists() else []
    a1, a2, m1, r1 = "a" * 40, "b" * 40, "c" * 40, "e" * 40
    born_keys = ["held " + a1[:7], "held " + a2[:7], "held " + m1[:7], "fetch failing", "probe failing", "rigkid not started", "rigkid keeps dying", "book rig_owner halted", "queue queue/r does not apply"]
    nb = Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: True)
    nb.sync(Standing({"held " + a1[:7]: Alert("held a", SESSIONS, "the queue's look"), "held " + a2[:7]: Alert("held b", SESSIONS, "the queue's look"),
                      "held " + m1[:7]: Alert("held main", SESSIONS, "the code duty's look"), "fetch failing": Alert("unreachable", SESSIONS, "the fetch"),
                      "probe failing": Alert("silent", SESSIONS, "the probe"), "rigkid not started": Alert("held by a stranger", SESSIONS, "rigkid's start"), "rigkid keeps dying": Alert("last exit", SESSIONS, "rigkid's crashes"), "queue queue/r does not apply": Alert("f.txt", SESSIONS, "the kept verdicts"),
                      "book rig_owner halted": Alert("IBKR refused the order", OWNER, "the book rig_owner")}))   # the supervisor before the restart said these
    books = paths.books_dir(LOCAL)
    (books / "rig_owner").mkdir(parents=True, exist_ok=True)
    fileio.write_json(books / "rig_owner" / "state.json", {"status": "halted", "reason": "IBKR refused the order"})
    kept_write(sup_dir() / "crashes_rigkid.json", {"exits": [], "paused_until": time.time() + 600})   # the child was paused when the supervisor ended: no start is tried at birth
    kept_write(sup_dir() / "refused.json", {"queue/r": [r1, ["f.txt"]]})   # the queue's refusal of a tip, from before the restart
    kid = Child("rigkid", [sys.executable, "-c", "pass"], cwd=tmp, blocked=lambda: "held by a stranger")
    code = Code(tmp, slog, "origin", gate_cmds=[])                  # born: no look made, no fetch answered
    code.git = lambda *a, **k: (1, "", "github cannot be reached")
    code.batch, code.batch_kept = {"cand": None, "tips": [], "alone": []}, tmp / "batch_ends.json"      # this rig's own queue, apart from the queue rigs before it
    queued = [("queue/a", a1), ("queue/b", a2), ("queue/r", r1)]
    code._queued = lambda: list(queued)
    code.door = lambda sha, _from=(): (None, ["no record points at it"])
    popped = []
    sup = Supervisor(live=tmp, children=[kid], code=code, notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: popped.append(t_) or True), port=0)   # THE RESTART: a new supervisor, the same told file
    sup.probe = Probe(front=1, ask=lambda path: landing.Reply(secs=0.0, status=0), things=[("menu", "b", "/saved")], slo=tmp / "slo_none_ends.jsonl", kept=tmp / "slo_kept_ends.json")
    told = lambda: set(sup.notifier.notified)
    n0 = len(said())
    ev0 = sup.active_events()
    sup.notifier.sync(ev0)
    check("AN ALERT ENDS WHEN ITS FACT IS KNOWN TO HAVE ENDED: a supervisor born with alerts said, before any source is read (the queue's look, the code duty's look, the fetch, the probe, "
          "a paused child's start): its first sync says nothing and forgets nothing - the halted book, read at once, not popped again",
          said()[n0:] == [] and set(born_keys) <= told() and popped == [] and {"the queue's look", "the code duty's look", "the fetch", "the probe", "rigkid's start"} <= ev0.unread
          and "the book rig_owner" not in ev0.unread and "book rig_owner halted" in ev0, (said()[n0:], sorted(told()), sorted(ev0.unread), popped))
    from brokers import session as S_
    nt_ = {"seen": False, "words": "NOT - asked through this computer's other addresses, the gateway did not refuse: the websocket from 192.0.2.6: answered 101 Switching Protocols"}
    fact_ = lambda oh, age=0: S_.summary({"owner": "1@2", "only_here": oh, "epoch": time.time(), "age_s": age})
    sup.gateway = fact_(dict(nt_, machine={"kept_out": False, "words": "this computer's firewall lets other computers in at port 5000: on Public networks the rule 'Java(TM) Platform SE binary' lets this program in", "read": "t"}))
    ev_g = sup.active_events()
    sup.gateway = fact_(nt_)
    ev_u = sup.active_events()
    sup.gateway = fact_(nt_, age=S_.STALE_S + 1)
    ev_q = sup.active_events()
    sup.gateway = fact_(dict(nt_, machine={"kept_out": None, "words": "this computer's firewall could not be read", "read": "t"}))
    ev_n = sup.active_events()
    sup.gateway = fact_(dict(nt_, machine={"kept_out": True, "words": "on Public networks the rule 'Orchard: this computer only' blocks the port", "read": "t"}))
    ev_k = sup.active_events()
    sup.gateway = fact_({"seen": True, "words": "seen: the gateway refused this computer's own asks through 192.0.2.6"})
    ev_s = sup.active_events()
    sup.gateway = None
    a_ = ev_g.get("gateway answers other computers")
    check("OTHER COMPUTERS REACH THE GATEWAY - the owner's alert, through the fact's one reading: the gateway's NOT with the firewall letting in, naming the rule, the one command to run as "
          "administrator in its words; the firewall not known, the alert too, and its first read under way while the owner speaks none (not known yet), once the owner is silent the alert; kept out by the firewall, none; the gateway refusing, none; the session fact not read yet, its source unread",
          a_ is not None and a_.to == OWNER and "'Java(TM) Platform SE binary'" in a_ and "websocket from 192.0.2.6" in a_ and "administrator" in a_
          and firewall_command() in a_ and firewall_command() == 'New-NetFirewallRule -DisplayName "Orchard: this computer only" -Direction Inbound -Protocol TCP -LocalPort 5000,8700,8770 -Action Block -Profile Any'
          and "gateway answers other computers" not in ev_u and "the gateway's door" not in ev_u.unread and "gateway answers other computers" in ev_q and "went silent" in ev_q["gateway answers other computers"]
          and "gateway answers other computers" in ev_n and "could not be read" in ev_n["gateway answers other computers"]
          and "gateway answers other computers" not in ev_k and "the gateway's door" not in ev_k.unread and "gateway answers other computers" not in ev_s and "the gateway's door" not in ev_s.unread
          and "the gateway's door" in ev0.unread, (sorted(ev_g), str(a_), sorted(ev_k), sorted(ev_s), sorted(ev0.unread)))
    code.fetch()                                          # one fetch fails: a failure begun before this supervisor was born, of a length not known
    sup.probe.tick(now=1000.0)                            # one silence: the run it continues is not known
    code._from_queue()                                    # THE QUEUE'S FIRST LOOK: both tips still held
    ev1 = sup.active_events()
    sup.notifier.sync(ev1)
    check("...after the queue's first look, the tips still held are not said again; one failed fetch and one silent probe since birth are still not known and end nothing; "
          "the queue's refusal, kept across the restart, is not said again and its tip is neither tried again nor taken for held",
          said()[n0:] == [] and set(born_keys) <= told() and "the queue's look" not in ev1.unread and {"the fetch", "the probe"} <= ev1.unread
          and ("held " + a1[:7]) in ev1 and ("held " + a2[:7]) in ev1 and "queue queue/r does not apply" in ev1 and ("held " + r1[:7]) not in ev1, (said()[n0:], sorted(ev1.unread), sorted(ev1)))
    queued.remove(("queue/b", a2))
    code._from_queue()
    sup.notifier.sync(sup.active_events())
    gone_b = ("held " + a2[:7]) not in told()
    queued.append(("queue/b", a2))
    code._from_queue()
    sup.notifier.sync(sup.active_events())
    check("...a tip no longer held (its branch gone) is forgotten at the look that finds it gone, and its return is said once", gone_b and said()[n0:] == ["held " + a2[:7]], (gone_b, said()[n0:]))
    code._duty = lambda: (code.held.update(main=(m1, ["no record points at it"])), False)[1]
    code.tick()                                           # THE CODE DUTY'S FIRST LOOK: main still held
    for k_ in (1, 2):
        sup.probe.tick(now=1000.0 + k_ * PROBE_EVERY)     # three silences running: the run is known, and it stands
    sup.notifier.sync(sup.active_events())
    check("...after the code duty's first tick, main still held is not said again; three silences make the probe's run known, and standing it is not said again",
          said()[n0:] == ["held " + a2[:7]] and {"held " + m1[:7], "probe failing"} <= told(), (said()[n0:], sorted(told())))
    code.held.pop("main")
    code._duty = lambda: False
    code.tick()
    code.git = lambda *a, **k: (0, "", "")
    code.fetch()                                          # a fetch answers: the fetch's fact is known, and it is not failing
    sup.probe.ask = lambda path: landing.Reply(secs=0.1, status=200, code="c1", made="0")
    sup.probe.tick(now=1000.0 + 3 * PROBE_EVERY)          # a probe answers
    kid.paused_until = 0.0
    kid.tick(slog)                                        # the pause over, the start is tried: refused, held by a stranger as before
    ev2 = sup.active_events()
    sup.notifier.sync(ev2)
    check("...main no longer held, a fetch answering and a probe answering end their alerts (forgotten, so a return is said); a child refused its start as before is not said again",
          not ({"held " + m1[:7], "fetch failing", "probe failing"} & told()) and "rigkid not started" in told() and said()[n0:] == ["held " + a2[:7]]
          and not ({"the fetch", "the probe", "rigkid's start", "the code duty's look"} & ev2.unread), (sorted(told()), said()[n0:], sorted(ev2.unread)))
    (books / "rig_owner" / "state.json").write_text("{half a file", encoding="utf-8")
    sup.books = sup.read_books()
    ev3 = sup.active_events()
    sup.notifier.sync(ev3)
    kept_unread = "book rig_owner halted" in told() and "the book rig_owner" in ev3.unread
    fileio.write_json(books / "rig_owner" / "state.json", {"status": "running", "reason": ""})
    sup.books = sup.read_books()
    sup.notifier.sync(sup.active_events())
    ended = "book rig_owner halted" not in told()
    fileio.write_json(books / "rig_owner" / "state.json", {"status": "halted", "reason": "positions disagree"})
    (books / "rig_new").mkdir(parents=True, exist_ok=True)
    fileio.write_json(books / "rig_new" / "state.json", {"status": "halted", "reason": "IBKR refused the order"})
    sup.books = sup.read_books()
    sup.notifier.sync(sup.active_events())
    sup.notifier.sync(sup.active_events())
    check("THE OWNER'S ALERT ACROSS A RESTART: a book whose folder cannot be read ends nothing (not known); read again and running, its halt is forgotten; halted again it pops once, and a new halted book pops once",
          kept_unread and ended and sorted(popped) == ["Orchard: book rig_new halted", "Orchard: book rig_owner halted"],
          (kept_unread, ended, popped))
    shutil.rmtree(books / "rig_owner", ignore_errors=True)
    shutil.rmtree(books / "rig_new", ignore_errors=True)
    sup.books = sup.read_books()
    sup.notifier.sync(sup.active_events())
    # (b) the service level over a run of minutes, through the real notifier: release R, the hour's asks by minute
    T0, R = 3_000_000.0, "d" * 40
    asks = {k: 3 for k in range(0, 20)}
    asks.update({k: 1 for k in range(20, 30)})
    asks.update({k: 3 for k in range(30, 50)})
    asks.update({k: 2 for k in range(90, 110)})
    over = {25: 1, 100: 1}                                # one slow ask at minute 25, another at minute 100
    slo = tmp / "slo_ends.jsonl"
    slo.write_text("\n" + "\n".join(json.dumps({"minute": T0 + 60 * k, "code": R, "asks": a, "over": over.get(k, 0), "slowest": 3.4 if over.get(k) else 0.4, "path": "/books" if over.get(k) else "/saved",
                                                "routes": {"/books" if over.get(k) else "/saved": [a, over.get(k, 0), 3.4 if over.get(k) else 0.4]}}) for k, a in sorted(asks.items())) + "\n", encoding="utf-8")
    q = Probe(front=1, ask=lambda path: landing.Reply(secs=0.1, status=200, code="c1", made="0"), things=[], answering=lambda: R, slo=slo, kept=tmp / "slo_kept_ends_b.json")
    nq = Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: True)
    n1, counts, words = len(said()), {}, {}
    for n_ in range(1, 200):
        now_ = T0 + 60 * n_
        ev_ = q.events(now=now_)
        nq.sync(ev_)
        counts[n_] = q.service_level(now=now_)["asks"]
        words[n_] = ev_.get("service level missed")
        if n_ == 120:
            n_second = len([k for k in said()[n1:] if k == "service level missed"])
    tellings = [k for k in said()[n1:] if k == "service level missed"]
    first = [n_ for n_ in range(26, 86)]
    shape = max(counts[n_] for n_ in first) >= 100 and any(counts[n_] < 100 <= counts[m_] and m_ < n_ for n_ in first for m_ in first) and min(counts[n_] for n_ in first) >= 20
    check("THE SERVICE LEVEL ENDS WHEN ITS HOUR HOLDS NO ASK OVER THE STANDARD: one slow ask is told once while the hour's count rises through a hundred and falls back, standing all its hour "
          "(its words as they stand), ended once it has left the hour; a second slow ask after it is told again; the calm hour after ends it",
          shape and all(words[n_] for n_ in first) and words[86] is None and n_second == 2 and len(tellings) == 2 and words[101] and words[199] is None
          and "1 of the user's" in words[26] and words[26] != words[45], (shape, [n_ for n_ in first if not words[n_]][:5], len(tellings), n_second, words[86], words[199]))


def _under_way_rig(check, gw, told, sha_c):
    """WHAT THE SUPERVISOR IS DOING NOW: a gate, a landing and the nightly each say so in the status while they run - read at the moment its
    worktree is made, the landing inside its stand - and nothing is under way after it ends, green, red or raised."""
    seen = []
    real_git = gw.git

    def spy(*args, timeout=60):
        if args[:2] == ("worktree", "add"):
            seen.append(gw.status()["under_way"])
        return real_git(*args, timeout=timeout)
    gw.git = spy
    after = []
    told["body"] = "a change\n\nProves: none\n"
    g_ok = gw.run_gate(sha_c, "b" * 40)
    after.append(gw.under_way)
    told["body"] = "a change\n\nProves: all\n"
    g_red = gw.run_gate(sha_c, "b" * 40)
    after.append(gw.under_way)
    told["suite"], told["harness"] = 'print("RESULT: 1/1 passed")', 'print("RESULT: ALL PASS")'
    n_ok = gw.run_nightly(sha_c, 11)
    after.append(gw.under_way)
    told["harness"] = 'import sys; print("FAIL a harness"); sys.exit(1)'
    n_red = gw.run_nightly(sha_c, 12)
    after.append(gw.under_way)
    gw.git = real_git

    class Stood:
        waiting = None

        def stand(self, sha, doing, said=lambda words: None):
            with doing():
                said("making the world this code reads: 3 of 9 securities identified, about 1 min")
                seen.append(dict(gw.status()["under_way"]))
                if sha == "f" * 40:
                    raise RuntimeError("the warm raised")
            return True

        def status(self):
            return None
    gw.versions = Stood()
    l_ok = gw.stand("d" * 40)
    after.append(gw.under_way)
    try:
        gw.stand("f" * 40)
        raised = None
    except RuntimeError as ex:
        raised = str(ex)
    after.append(gw.under_way)
    gw.versions = None
    said = [(u or {}).get("what") for u in seen]
    shas = [(u or {}).get("sha") for u in seen]
    check("WHAT THE SUPERVISOR IS DOING NOW: while a gate, the nightly and a landing run the status says which and for what commit, since when - a green and a red gate, a green and a red nightly, a landing that stands and one that raises; after each ends, nothing under way",
          said == ["gate", "gate", "nightly", "nightly", "landing", "landing"] and shas == [sha_c] * 4 + ["d" * 40, "f" * 40] and all((u or {}).get("since") for u in seen)
          and after == [None] * 6 and g_ok["ok"] and not g_red["ok"] and n_ok["ok"] and not n_red["ok"] and l_ok and raised == "the warm raised", (said, shas, after))
    import types
    ns = types.SimpleNamespace(lock=threading.Lock(), status={"code": {"follows": "origin", "origin": "a" * 40, "head": "b" * 40, "gate": None, "under_way": {"what": "nightly", "sha": "c" * 40, "since": "x"}}})
    on = Supervisor.one_line(ns)
    ns.status["code"]["under_way"] = None
    off = Supervisor.one_line(ns)
    check("...and the one line a follower sees says the fact, never a guess from the heads: the nightly under way, then nothing under way though origin and head differ",
          "nightly for ccccccc under way since x" in on and "nothing under way" in off and "gate running" not in off, (on, off))
    landed_said = [(u or {}).get("said") for u in seen if (u or {}).get("what") == "landing"]
    check("...and a candidate's pass run inside its landing says its words beside the landing under way",
          landed_said and all(w_ == "making the world this code reads: 3 of 9 securities identified, about 1 min" for w_ in landed_said), landed_said)
    wt_ = {"sha": "d" * 40, "why": "the answering code's own world does not stand (facts: the store's sessions moved): what its pass would read is not settled", "since": "y"}
    gw.versions = types.SimpleNamespace(waiting=wt_, status=lambda: None)
    st_w = gw.status()
    gw.versions = types.SimpleNamespace(waiting=None, status=lambda: None)
    st_n = gw.status()
    gw.versions = None
    ns.status["code"]["waits"] = wt_
    line_w = Supervisor.one_line(ns)
    check("A CANDIDATE THAT WAITS IS SAID WHERE A PERSON LOOKS: the status says which code waits, on what, since when - the words its wait logs - and the one line says "
          "it beside what is under way; when the wait ends, nothing",
          st_w.get("waits") == wt_ and st_n.get("waits") is None and "ddddddd waits since y: the answering code's own world does not stand" in line_w, (st_w.get("waits"), st_n.get("waits"), line_w))


def _versions_rig(check, tmp, py):
    """A LANDING THE USER NEVER NOTICES, the supervisor's part (the real port handed between two real servers is landing.py's rig). Real processes standing for servers; a real waiter on the alert; a real server outliving the process that started it."""
    said, made, saying, knowing = [], {}, {}, {}      # saying: port -> the grant a hand release says it holds (default: the one this supervisor names); knowing: port -> the words its code knows (default: this code's)
    was_hand, was_leave = landing.hand_over, landing.leave
    landing.hand_over = lambda old, new, front: said.append(("hand", old, new, front))
    landing.leave = lambda old: said.append(("leave", old))

    class Hand(Versions):
        def folder(self, sha):
            d = tmp / "hand" / sha
            (d / "app").mkdir(parents=True, exist_ok=True)
            return d

        def _provision(self, d):
            said.append(("provision", Path(d).name))

        def _stands(self, d, *_words, **_said):      # the world a hand version reads stands (the world's own rig: _world_for_rig)
            return {"stands": True, "why": None, "world": None}

        def _wait_up(self, port, limit=180):
            said.append(("up", port))

        def _remove_folder(self, d):
            said.append(("removed", Path(d).name))
            return True

        def child(self, sha, port, front):
            ch = Child("server", [py, "-c", "import time; time.sleep(120)"], cwd=self.folder(sha) / "app", own_log=True, on_start=self._started)
            made[port] = ch
            return ch

        def _said(self, port):
            return {"page": "page-%d" % port, "codes": {"members": "code-%d" % port}, "pid": made[port].pid, "proc": procs.said(procs.of(made[port].pid)), "grant": saying.get(port, saying["*"] if "*" in saying else sorted(SERVER_GRANT)),
                    "knows": knowing.get(port, knowing["*"] if "*" in knowing else sorted(paths.GRANT_WORDS))}

    def warm(d, port, old_port, glog):
        said.append(("warm", Path(d).name, port, old_port))
        return verdicts[Path(d).name]

    verdicts = {"bbb": {"ready": True, "asks": 2}, "ccc": {"ready": False, "why": "mix 'a': the new code answers 500, the old one 200"},
                "ggg": {"ready": True, "asks": 2}, "hhh": {"ready": True, "asks": 2},
                "ddd": {"ready": True, "asks": 2, "refused_once": ["open \"desktop's page open\": the new code refuses 1 part of its 200 where the old one answers 200; asked again, it answered"]}}
    v = Hand(tmp, Log("rig"), 1, warm=warm)
    port_a = a_port()
    old = v.child("aaa", port_a, True)
    old.start()
    v.current, v.sha, v.port = old, "aaa", port_a
    v._list(old, "aaa", port_a)
    v.children = [old]
    try:
        entered = []
        mark = lambda: (entered.append(1), contextlib.nullcontext())[1]
        check("a commit already answering asks nothing, and marks no landing under way", v.stand("aaa", doing=mark) and not said and not entered)
        stood = v.stand("bbb")
        names = [s[0] for s in said]
        new = v.children[0]
        port_b = v.port
        check("A GREEN COMMIT: its folder, its server beside the one answering on a port the system gave, the warm, the port handed, the old one told to leave, in that order; the new one is the child now and a crash of it binds the port",
              stood and names == ["provision", "up", "up", "warm", "hand", "leave"] and said[1:3] == [("up", port_b), ("up", JUDGE_PORT)] and said[3] == ("warm", "bbb", port_b, JUDGE_PORT) and port_b not in (port_a, JUDGE_PORT)
              and new is not old and new.alive() and new.argv[-2:] == ["--front", str(SERVER_PORT)] and v.sha == "bbb", said)
        stood_ = {"the release on the user's port": _stood(py, Versions.child(v, "fff", a_port(), True).environ()), "a release beside it": _stood(py, Versions.child(v, "fff", a_port(), False).environ()),
                  "the release once it has taken the port": _stood(py, new.environ()), "the warm": _stood(py, Versions._warm_env(v))}
        check("A RELEASE STANDS WHERE ITS PLACE SAYS, READ BACK FROM A REAL PROCESS: started with the environment the supervisor's own code builds, the release on the user's port and the one that "
              "has taken it stand in the foreground, a release beside it and the warm in the background (env.standing_of)",
              stood_ == {"the release on the user's port": env.FOREGROUND, "a release beside it": env.BACKGROUND, "the release once it has taken the port": env.FOREGROUND, "the warm": env.BACKGROUND}, stood_)
        pid_v = sup_dir() / "supervisor.pid"
        fileio.write_text(pid_v, procs.said(procs.me()))
        held_ = {"the release on the user's port": _granted(py, dict(Versions.child(v, "fff", a_port(), True).environ(), ORCHARD_SUP_PID=procs.said(procs.me()))),
                 "the warm": _granted(py, Versions._warm_env(v))}
        pid_v.unlink()
        check("A RELEASE HOLDS ITS GRANT, THE WARM NONE, READ BACK FROM A REAL PROCESS: the server writes the world's data, the saved work and the books as today and keeps in the machine's kept "
              "root; the warm only asks it (paths.grant)",
              held_ == {"the release on the user's port": ",".join(sorted(SERVER_GRANT)) + "|" + str(paths.MACHINE_KEPT), "the warm": "-|" + str(paths.PROVING_KEPT)}, held_)
        rel_ = fileio.read_json(v.kept)
        rb_ = rel_["releases"].get(str(port_b)) or {}
        check("THE RELEASES ARE A SET, KEPT ON DISK so the next supervisor finds them (2026-11-10): the new one answering, listed with what it said it is "
              "(its page's version, its codes) and the process; the old one still listed while it runs",
              rel_["current"] == port_b and rb_.get("sha") == "bbb" and rb_.get("pid") == new.pid and rb_.get("page") == "page-%d" % port_b and rb_.get("codes") == {"members": "code-%d" % port_b}
              and (rel_["releases"].get(str(port_a)) or {}).get("sha") == "aaa", rel_)
        notes = [json.loads(x) for x in (sup_dir() / "releases.jsonl").read_text(encoding="utf-8").splitlines()]
        check("THE OLD CODE'S JUDGE: the version answering started again on its own port for the comparison, and stopped after it; and THE RELEASE NOTES: what landed, from what, its warm",
              ("up", JUDGE_PORT) in said and notes[-1]["sha"] == "bbb" and notes[-1]["from"] == "aaa" and notes[-1]["warm"]["asks"] == 2 and v.status()["releases"][-1]["sha"] == "bbb", notes)
        v.tick()
        check("the folder of the version that left stays while it runs, and its entry in the set", old.alive() and ("removed", "aaa") not in said and str(port_a) in fileio.read_json(v.kept)["releases"])
        old.stop()
        v.tick()
        check("and both go once it has exited", ("removed", "aaa") in said and not v.retired and str(port_a) not in fileio.read_json(v.kept)["releases"])
        # A RELEASE THAT HOLDS ANOTHER GRANT IS REPLACED BY THE SAME SWITCH: a release of the commit answering, kept across a restart, started by a
        # supervisor that named it none (the code before the grant, or a landing that changed the words) - judged by what it says it holds
        w = Hand(tmp, Log("rig"), 1, warm=warm)
        port_w = a_port()
        cur_w = w.child("bbb", port_w, True)
        cur_w.start()
        w.current, w.sha, w.port, w.children = cur_w, "bbb", port_w, [cur_w]
        saying[port_w] = []
        w._list(cur_w, "bbb", port_w)
        said.clear()
        replaced = w.stand("bbb")
        names_w = [s_[0] for s_ in said]
        notes_w = [json.loads(x) for x in (sup_dir() / "releases.jsonl").read_text(encoding="utf-8").splitlines()]
        check("A RELEASE THAT HOLDS ANOTHER GRANT IS REPLACED BY THE SAME SWITCH: the release answering on the commit at the head, saying it holds none where this supervisor names "
              "it its words (SERVER_GRANT), has its own commit stood beside it - warmed, the port handed, the old one told to leave - and the one answering holds the named words",
              replaced and names_w == ["provision", "up", "up", "warm", "hand", "leave"] and said[-1] == ("leave", port_w) and w.sha == "bbb" and w.port != port_w
              and w.children[0] is not cur_w and w.holds_named(), said)
        check("A SWITCH THAT IS NOT A LANDING SAYS WHAT IT IS: its note (and the status that reads it) and its log line says the release on the same commit was replaced to hold its grant - the words it said "
              "and the words named - where a landing's note says none of that",
              notes_w[-1]["sha"] == notes_w[-1]["from"] == "bbb" and notes_w[-1].get("replaced") == switch_said("bbb", "bbb", [])
              and "it said none, the supervisor names " + ", ".join(sorted(SERVER_GRANT)) in (notes_w[-1].get("replaced") or "") and w.status()["releases"][-1].get("replaced") == notes_w[-1]["replaced"]
              and "replaced" not in notes[-1] and switch_said("bbb", "aaa", []) is None
              and "release bbb: answers now - the release on bbb replaced to hold its grant" in w.log.path.read_text(encoding="utf-8"), notes_w[-1])
        said.clear()
        check("...and one that holds them is asked nothing again", w.stand("bbb") and not said, said)
        saying["*"] = None                               # every release this supervisor starts says it holds nothing (the grant's fault, by hand)
        with w.set_lock:
            w.listed[w.port]["grant"] = None
        said.clear()
        churned = w.stand("bbb")
        said_once = [s_[0] for s_ in said]
        said.clear()
        check("...A REPLACEMENT THAT STILL SAYS OTHER WORDS IS A FAULT SAID ONCE, never stood again in a loop: held, in words, and not warmed again",
              churned and said_once == ["provision", "up", "up", "warm", "hand", "leave"] and "says it holds None" in w.held.get("bbb", {}).get("why", "") and not w.stand("bbb") and not said,
              (said_once, w.held.get("bbb")))
        saying.pop("*")
        # A PROCESS HOLDS ONLY WORDS ITS OWN CODE KNOWS, AND IS JUDGED ON THOSE: a release whose code does not know a word this supervisor names (a word
        # added, removed or renamed by a landing, either way) lacks only that word and is whole; one whose code knows a named word it does not hold is replaced once
        u = Hand(tmp, Log("rig"), 1, warm=warm)
        port_u = a_port()
        cur_u = u.child("eee", port_u, True)
        cur_u.start()
        u.current, u.sha, u.port, u.children = cur_u, "eee", port_u, [cur_u]
        one_ = sorted(SERVER_GRANT)[0]                                    # any word named: by hand, a code that does not know it
        not_one = sorted(set(paths.GRANT_WORDS) - {one_})
        saying[port_u], knowing[port_u] = sorted(set(SERVER_GRANT) - {one_}), not_one
        u._list(cur_u, "eee", port_u)
        said.clear()
        adopted_u = u.stand("eee")
        check("A RELEASE WHOSE CODE DOES NOT KNOW A NAMED WORD LACKS ONLY THAT WORD AND IS WHOLE: adopted on the commit at the head, holding every named word its code knows, "
              "it is asked nothing - not stood again, not held",
              adopted_u and not said and "eee" not in u.held and u.port == port_u and u.holds_named() and u.owed() == sorted(set(SERVER_GRANT) - {one_}), (said, u.held.get("eee"), u.owed()))
        saying["*"], knowing["*"] = sorted(set(SERVER_GRANT) - {one_}), not_one
        said.clear()
        stood_g = u.stand("ggg")
        names_g = [s_[0] for s_ in said]
        check("...AND A RELEASE THIS SUPERVISOR STARTS, HANDED A WORD ITS CODE DOES NOT KNOW, holds the rest and is accepted: the landing answers, never held, never stood again",
              stood_g and names_g == ["provision", "up", "up", "warm", "hand", "leave"] and u.sha == "ggg" and "ggg" not in u.held and u.holds_named(), (names_g, u.held.get("ggg")))
        saying.pop("*")
        knowing.pop("*")
        x = Hand(tmp, Log("rig"), 1, warm=warm)
        port_x = a_port()
        cur_x = x.child("hhh", port_x, True)
        cur_x.start()
        x.current, x.sha, x.port, x.children = cur_x, "hhh", port_x, [cur_x]
        saying[port_x] = sorted(set(SERVER_GRANT) - {one_})        # handed by a supervisor of other words: its code knows every word named, it holds one fewer
        x._list(cur_x, "hhh", port_x)
        said.clear()
        replaced_x = x.stand("hhh")
        names_x = [s_[0] for s_ in said]
        said.clear()
        again_x = x.stand("hhh")
        check("...A RELEASE WHOSE CODE KNOWS A NAMED WORD IT DOES NOT HOLD IS REPLACED ONCE by the same switch, said as one (switch_said); the replacement holds every named word, "
              "is asked nothing again - never a loop - and nothing is held",
              replaced_x and names_x == ["provision", "up", "up", "warm", "hand", "leave"] and x.port != port_x and x.holds_named() and again_x and not said and "hhh" not in x.held
              and "release hhh: answers now - %s" % switch_said("hhh", "hhh", saying[port_x]) in x.log.path.read_text(encoding="utf-8"), (names_x, said, x.held.get("hhh")))
        for ch_ in [w.current, u.current, x.current] + [e_[0] for e_ in w.retired + u.retired + x.retired] + [cur_w, cur_u, cur_x]:
            if ch_ is not None:
                ch_.stop()
        vers_ = sup_dir() / "versions"
        for n_ in ("x", "y", "z"):
            (vers_ / n_).mkdir(parents=True, exist_ok=True)
        v.folder_of[1] = vers_ / "x"
        v.retired.append((None, vers_ / "y", None))
        said.clear()
        v._sweep_folders()
        v.folder_of.pop(1)
        v.retired.pop()
        check("THE FOLDER SWEEP KEEPS EVERY RUNNING RELEASE'S FOLDER (2026-11-10, item 11): a listed release's and one leaving stand, a folder no release reads goes",
              said == [("removed", "z")], said)
        said.clear()
        stood = v.stand("ccc")
        nxt_stopped = v.retired and v.retired[-1][0] is not None and not v.retired[-1][0].alive()
        check("A VERSION THAT DOES NOT STAND STAYS OUT: its server stopped, the port not asked of anyone, the one answering still the child, the set holding it alone", not stood and nxt_stopped and v.children[0] is new and new.alive() and v.sha == "bbb"
              and [s[0] for s in said] == ["provision", "up", "up", "warm"] and set(fileio.read_json(v.kept)["releases"]) == {str(port_b)}, said)
        said.clear()
        check("...and is not warmed again each minute, nor marked a landing under way", not v.stand("ccc", doing=mark) and not said and not entered and fileio.read_json(v.held_kept)["ccc"]["why"].startswith("mix 'a'"))
        waiter = subprocess.Popen([py, str(Path(__file__).resolve()), "--wait-alert"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                  env=dict(os.environ, ORCHARD_STATE=str(LOCAL), PYTHONIOENCODING="utf-8", CLAUDE_CODE_HOST_SESSION_ID="local_the-rig-session"))
        t0 = time.time()
        while time.time() - t0 < 30 and not (sup_dir() / "alerts.wait").exists():
            time.sleep(0.2)
        time.sleep(0.5)
        check("the waiter waits, saying nothing, until an alert is said", waiter.poll() is None)
        check("THE WAIT NAMES THE SESSION IT RUNS IN, as the app tells its processes: the operations room, read by the roles hook",
              fileio.read_json(sup_dir() / "alerts.wait").get("session") == "local_the-rig-session", fileio.read_json(sup_dir() / "alerts.wait"))
        code_ = Code(tmp, Log("rig"), "origin", gate_cmds=[])
        code_.versions, code_.candidate, code_.head, code_.origin = v, "ccc", "bbb", "bbb"
        code_.reads = 1                                   # its heads handed in, as a read of them would give
        sup_ = Supervisor(live=tmp, children=[], code=code_, notifier=Notifier(Log("rig"), send=lambda s_, b_: None, popup=lambda t_, b_: None), port=0)
        ev_ = sup_.active_events()
        import refresh as _rf
        st_was = paths.STATE
        try:
            paths.STATE = Path(tmp) / "refresh_rig"           # the refresh's files in a state of the rig's own: every one of them moves with it (refresh.state_file)
            st_f = _rf.state_file("status")
            fileio.write_json(st_f, {"error": {"where": "build", "msg": "KeyError: 'life'", "when": "2026-11-10T10:04:08"}})
            ev_build = sup_.active_events()
            fileio.write_json(st_f, {"error": {"where": "sync", "msg": "a network blip", "when": "2026-11-10T10:05:00"}})
            ev_sync = sup_.active_events()
            fileio.write_json(st_f, {"error": None, "last_ok": "2026-11-10T12:45:05"})
            ev_ok = sup_.active_events()
            st_f.unlink()
            ev_none = sup_.active_events()
            st_f.write_text("{not json", encoding="utf-8")
            ev_bent = sup_.active_events()
        finally:
            paths.STATE = st_was
        check("A FAILED REFRESH BUILD IS AN ALERT (2026-11-10: 28 builds failed over two hours and nothing said so): while the refresh's status holds the world build's "
              "error, in its words, saying what resumes it; a sync's error, a clean status and no status yet are none; a status that cannot be read is one, saying so",
              "refresh build failing" in ev_build and "life" in ev_build["refresh build failing"] and "WHAT RESUMES IT" in ev_build["refresh build failing"]
              and "refresh build failing" not in ev_sync and "refresh build failing" not in ev_ok and "refresh build failing" not in ev_none
              and "could not be read" in ev_bent.get("refresh build failing", ""), (ev_build.get("refresh build failing"), sorted(ev_sync), ev_bent.get("refresh build failing")))
        import sign_in as _si
        try:
            paths.STATE = Path(tmp) / "sign_in_rig"
            ev_quiet, t_ = sup_.active_events(), time.time()
            _si.home().mkdir(parents=True)
            fileio.write_json(_si.home() / "wrongs.json", {"peers": {}, "at": [t_ - 60 * k_ for k_ in range(_si.ALERT_AT)]})
            ev_tried = sup_.active_events()
            fileio.write_json(_si.home() / "wrongs.json", {"peers": {}, "at": [t_ - _si.HOUR - 60 * k_ for k_ in range(_si.ALERT_AT)]})
            ev_past = sup_.active_events()
            (_si.home() / "wrongs.json").write_text("{not json", encoding="utf-8")
            ev_torn = sup_.active_events()
        finally:
            paths.STATE = st_was
        a_ = ev_tried.get("wrong passwords at the sign-in")
        check("SOMEONE GUESSING AT THE SIGN-IN IS THE OWNER'S ALERT: ten wrong passwords in an hour, saying how to shut it; over when they are an hour old, none with no sign-in, and a record that cannot be read is not known",
              a_ is not None and a_.to == OWNER and "--close" in a_ and not any("wrong passwords at the sign-in" in e_ for e_ in (ev_quiet, ev_past, ev_torn)) and "the sign-in" in ev_torn.unread and "the sign-in" not in ev_past.unread, (a_, sorted(ev_torn.unread)))
        import rounds as _rn
        st_was_ = paths.STATE
        try:
            paths.STATE = Path(tmp) / "rounds_rig"
            _rn.said("trader", "AttributeError: '_Series' object has no attribute 'seen'")
            _rn.said("maker", None)
            ev_fail = sup_.active_events()
            _rn.said("trader", None)
            ev_pass = sup_.active_events()
        finally:
            paths.STATE = st_was_
        check("A LOOP'S FAILING ROUND IS AN ALERT AT ONCE (every trader round failed for days, said only in its own log): a loop whose last round failed is '<name> failing', "
              "in its words, saying what resumes it; a loop whose round passed is none, and the first round that passes clears it",
              "seen" in ev_fail.get("trader failing", "") and "WHAT RESUMES IT: Every round of that loop fails" in ev_fail["trader failing"] and "maker failing" not in ev_fail
              and "trader failing" not in ev_pass, (ev_fail.get("trader failing"), sorted(ev_pass)))
        nw_was = paths.STATE
        try:
            paths.STATE = Path(tmp) / "newest_rig"
            nw_f = _rf.state_file("newest")
            sndk_ = {"t": "SNDK@2025-02-24", "ticker": "SNDK", "start": 1794200400000, "served": 886.51 / 72, "vendor": 886.51, "factor": 1 / 72}
            fileio.write_json(nw_f, {"differs": [sndk_], "at": "2026-11-11T02:30:00"})
            ev_red = sup_.active_events()
            fileio.write_json(nw_f, {"differs": [], "at": "2026-11-11T03:30:00"})
            ev_green = sup_.active_events()
            fileio.write_json(nw_f, {"error": "RuntimeError: the world matrix is not built yet", "at": "2026-11-11T03:31:00"})
            ev_err = sup_.active_events()
            nw_f.unlink()
            ev_never = sup_.active_events()
            nw_f.write_text("{not json", encoding="utf-8")
            ev_bent_n = sup_.active_events()
            fileio.write_json(nw_f, {"differs": [dict(sndk_, t="N%02d" % i_) for i_ in range(12)], "at": "2026-11-11T03:32:00"})
            ev_many = sup_.active_events()
        finally:
            paths.STATE = nw_was
        k_n = "a served candle is not the vendor's"
        check("A SERVED CANDLE THAT IS NOT THE VENDOR'S IS AN ALERT: the last check's differences, each security named with the factor between the two, saying what resumes it; "
              "none when every newest candle was the vendor's or before a first check; a check that could not be made, or whose word cannot be read, is one; ten named, the rest counted",
              k_n in ev_red and "SNDK@2025-02-24 (SNDK) x0.0138889: $12.3126 served, the vendor's $886.51" in ev_red[k_n] and "WHAT RESUMES IT" in ev_red[k_n]
              and k_n not in ev_green and k_n not in ev_never and "could not be made" in ev_err.get(k_n, "") and "could not be read" in ev_bent_n.get(k_n, "")
              and "and 2 more" in ev_many.get(k_n, "") and "N09" in ev_many.get(k_n, "") and "N10" not in ev_many.get(k_n, ""), (ev_red.get(k_n), ev_err.get(k_n), ev_many.get(k_n)))
        check("a held version is an alert, in the words that held it, saying what resumes it", "landing held ccc" in ev_ and "the new code answers 500" in ev_["landing held ccc"] and "WHAT RESUMES IT" in ev_["landing held ccc"], ev_)
        sup_.notifier.sync(ev_)
        out_, _e = waiter.communicate(timeout=30)
        check("A HELD VERSION'S ALERT REACHES WHOEVER WAITS: the waiter wakes with the alert's key and its words, and says how to wait again from there", waiter.returncode == 0 and "landing held ccc" in out_ and "the new code answers 500" in out_ and "--from %d" % alerts_file().stat().st_size in out_, out_)
        sup_.notifier.sync(ev_)
        check("said once while it lasts", alerts_file().read_text(encoding="utf-8").count("landing held ccc") == 1)
        # AN ALERT REACHES WHO ACTS ON IT: the probe's service level and a halted book, each as active_events bears it, through the real
        # notifier into the real waiter, the pop-up and the status this supervisor writes, read by the server's own reader of it (/datastatus)
        popped_r = []
        sup_r = Supervisor(live=tmp, children=[], code=code_, notifier=Notifier(Log("rig"), send=lambda s_, b_: None, popup=lambda t_, b_: popped_r.append(t_) or True), port=0)
        slo_r = Path(tmp) / "slo_reach.jsonl"
        t_r = time.time()
        fileio.write_text(slo_r, "\n" + json.dumps({"minute": t_r - 600, "code": "eeeeeee", "asks": 40, "over": 3, "slowest": 25.1, "path": "/backtest?strategy=mix", "routes": {"/backtest": [40, 3, 25.1]}}) + "\n")
        sup_r.probe = Probe(front=1, ask=lambda path: landing.Reply(secs=0.1, status=200, code="c1", made="0"), things=[], answering=lambda: "eeeeeee", slo=slo_r, kept=Path(tmp) / "slo_kept_reach.json")
        server_a = "import sys, json; sys.argv = ['serve.py', '8999', '--verify']; sys.path.insert(0, r'%s'); import serve; print(json.dumps(serve._alerts()))" % str(Path(__file__).resolve().parent)

        def reached(ev_r):                                   # the waiter woken, the pop-up, the server's lines for the owner's bar - after the notifier and the status took ev_r
            wait_was = fileio.stat(sup_dir() / "alerts.wait").st_mtime_ns if (sup_dir() / "alerts.wait").exists() else None
            w_ = subprocess.Popen([py, str(Path(__file__).resolve()), "--wait-alert"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                  env=dict(os.environ, ORCHARD_STATE=str(LOCAL), PYTHONIOENCODING="utf-8"))
            t1_ = time.time()
            while time.time() - t1_ < 30 and (not (sup_dir() / "alerts.wait").exists() or fileio.stat(sup_dir() / "alerts.wait").st_mtime_ns == wait_was):
                time.sleep(0.2)                              # the waiter has taken where the file stands once it says it waits
            popped_r.clear()
            sup_r.notifier.sync(ev_r)
            sup_r.build_status(ev_r)
            out_w, _e = w_.communicate(timeout=30)
            r_ = subprocess.run([py, "-c", server_a], cwd=str(Path(__file__).resolve().parent), env=dict(os.environ, ORCHARD_LOCAL=str(paths.LOCAL), ORCHARD_STATE=str(LOCAL)), capture_output=True, text=True, timeout=120)   # the rig's own root handed down
            return out_w, list(popped_r), json.loads((r_.stdout.strip().splitlines() or ["null"])[-1])
        ev_slow = sup_r.active_events()
        w_slow, pop_slow, bar_slow = reached(ev_slow)
        sup_r.books = [{"name": "alpha", "status": "halted", "reason": "IBKR refused the order"}]
        ev_book = sup_r.active_events()
        w_book, pop_book, bar_book = reached(ev_book)
        check("AN ALERT REACHES WHO ACTS ON IT: a service-level alert wakes the waiter and reaches neither the pop-up nor the owner's bar (the server's lines from the status)",
              "service level missed" in ev_slow and ev_slow["service level missed"].to == SESSIONS and "ORCHARD ALERT" in w_slow and "service level missed" in w_slow
              and pop_slow == [] and bar_slow == [], (w_slow, pop_slow, bar_slow))
        check("...a halted book reaches all three: the waiter, the pop-up and the owner's bar, in its words as they stand, saying what resumes it - and the service level, standing beside it, still not the owner's bar",
              ev_book["book alpha halted"].to == OWNER and "book alpha halted" in w_book and "service level missed" not in w_book and pop_book == ["Orchard: book alpha halted"]
              and [a["key"] for a in bar_book] == ["book alpha halted"] and "IBKR refused the order" in bar_book[0]["text"] and "WHAT RESUMES IT" in bar_book[0]["text"], (w_book, pop_book, bar_book))
        said.clear()
        stood = v.stand("ddd")
        notes = [json.loads(x) for x in (sup_dir() / "releases.jsonl").read_text(encoding="utf-8").splitlines()]
        ev_ = sup_.active_events()
        kept_s = fileio.read_json(v.once_kept)
        check("A REFUSAL THAT STOPPED WHEN ASKED AGAIN HOLDS NOTHING: the version answers, the ask on the release notes' list, kept across restarts, and an alert while it answers that says nothing is held; "
              "no landing is said slower (what is slow is in its own [ask] line)",
              stood and v.sha == "ddd" and v.children[0].alive() and notes[-1]["sha"] == "ddd" and not any(k_.startswith("landed slower") for k_ in ev_)
              and list(kept_s) == ["ddd"] and notes[-1]["warm"]["refused_once"] == verdicts["ddd"]["refused_once"] and kept_s["ddd"]["asks"] == verdicts["ddd"]["refused_once"]
              and "landed refusing once ddd" in ev_ and "page open" in ev_["landed refusing once ddd"] and "Nothing is held" in ev_["landed refusing once ddd"], (stood, v.sha, notes[-1], kept_s, ev_))
        c_ = Code(tmp, Log("rig"), "origin", gate_cmds=[])
        c_.fetch = lambda: None
        merged = []
        c_.git = lambda *a, **k: (merged.append(a), (0, "", ""))[1]
        c_.refresh_heads = lambda: None
        c_.head, c_.origin, c_.gate = "bbb", "ddd", {"ddd": {"ok": True}}
        c_.door = lambda sha, _from=(): ("opened by the rig: this rig is the version's gate, the door's are its own", None)
        c_.versions = type("Out", (), {"stand": lambda self, sha, doing, said=None: False, "waiting": None})()
        check("the checkout does not move while the version stays out", c_.tick() is False and not any(a[0] == "merge" for a in merged), merged)
        c_.versions = type("In", (), {"stand": lambda self, sha, doing, said=None: True, "waiting": None})()
        check("and moves once the version answers", c_.tick() is True and any(a[0] == "merge" for a in merged), merged)
    finally:
        landing.hand_over, landing.leave = was_hand, was_leave
        for ch in [new, old] + list(v.children) + [r[0] for r in v.retired if r[0] is not None]:
            ch.stop()
    # a real server, started by a process that then exits
    import rig_release
    pidf = tmp / "supervisor.pid"
    port_, front_ = a_port(), a_port()
    starter = ("import os, subprocess, sys\n"
               "sys.path.insert(0, %r); import procs\n"
               "open(%r, 'w').write(procs.said(procs.me()))\n"
               "p = subprocess.Popen(%r, cwd=%r, env=dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()), ORCHARD_SUP_FILE=%r, ORCHARD_LOG=%r, ORCHARD_LOCAL=%r), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
               "creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)\n"
               "print(procs.said(procs.of(p.pid)))\n") % (str(ROOT / "library"), str(pidf), rig_release.as_it_is(port_, "--worker", "--compute-off", "--front", front_), str(HERE), str(pidf), str(tmp / "kept_server.log"), str(tmp / "kept_local"))
    srv_ = procs.heard(subprocess.run([py, "-c", starter], capture_output=True, text=True, timeout=60).stdout)
    t0 = time.time()
    while time.time() - t0 < 60 and not port_answers(port_):
        time.sleep(0.2)
    time.sleep(4.0)
    check("A SERVER OUTLIVES THE SUPERVISOR THAT STARTED IT: that process has exited, and it still answers", procs.running(srv_) and port_answers(port_) and landing.ask(port_, "/ping", timeout=5).status == 204)
    # THE PROBE AND THE ASK ARE ONE SEAM: a Probe with its own default ask, through a real server's port - its written line reads the real reply
    seam = Probe(front=port_, things=[("menu", "the saved strategies", "/saved")], slo=tmp / "slo_none.jsonl", kept=tmp / "slo_kept_seam.json")
    seam.tick(now=9000.0)
    seam_line = json.loads((logs_dir() / "probe.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    seam_code = landing.ask(port_, "/ping", timeout=5).code
    check("THE PROBE AND THE ASK ARE ONE SEAM: a Probe with its own default ask through a real server writes the reply's status and the code it names, and counts nothing failing",
          seam_line.get("status") == 200 and seam_line.get("name") == "the saved strategies" and bool(seam_code) and seam_line.get("code") == seam_code[:12] and seam.failing == 0, (seam_line, seam_code))
    check("its log is its own", "Orchard worker at" in (tmp / "kept_server.log").read_text(encoding="utf-8", errors="replace"))
    found = Child("server", [py], cwd=tmp, own_log=True)
    found.found(srv_)
    check("the next supervisor finds it: alive as itself (its pid and its moment)", found.alive() and found.pid == srv_.pid)

    class Found(Versions):
        def folder(self, sha):
            return HERE.parent
    v2 = Found(tmp, Log("rig"), 1, front=front_)
    cur_ = v2.first("not-the-one-answering")
    said_ = landing._landing(port_, "do=page")
    check("A RELEASE KEPT ACROSS A RESTART SAYS THE GRANT IT WAS BORN WITH, AND THE SUPERVISOR THAT ADOPTS IT READS IT: a real server started by a process that named it none (as the "
          "supervisor of the code before this one starts the release of a landing) says it holds none and the words its code knows (paths.GRANT_WORDS); adopted, it is listed with "
          "both and does not hold what this supervisor names",
          said_.get("grant") == [] and said_.get("knows") == sorted(paths.GRANT_WORDS) and fileio.read_json(v2.kept)["releases"][str(port_)]["grant"] == []
          and fileio.read_json(v2.kept)["releases"][str(port_)]["knows"] == sorted(paths.GRANT_WORDS) and not v2.holds_named(), said_)
    check("THE NEXT SUPERVISOR ASKS THE USER'S PORT WHICH RELEASE HOLDS IT (2026-11-10): its own port, its commit and its process as it says them, nothing kept trusted and nothing started; the set written",
          v2.port == port_ and v2.sha == said_["commit"] and cur_.alive() and cur_.pid == said_["pid"] and fileio.read_json(v2.kept)["current"] == port_
          and fileio.read_json(v2.kept)["releases"][str(port_)]["page"] == said_["page"], (v2.port, port_, v2.sha, said_))
    # THE ASK OF THE ANSWERING RELEASE'S LOCATIONS IS THE ASK OF ITS LANDING DOOR, ONE DEFINITION: a candidate's pass asks it through paths (its
    # own process, the port named as the supervisor names it), the supervisor through landing - both get the real server's locations; a GET there is refused
    asked_ = subprocess.run([py, "-c", "import json, paths; print(json.dumps(paths._answering_locations()))"], cwd=str(ROOT / "library"), capture_output=True, text=True, timeout=60,
                            env=dict(os.environ, ORCHARD_ANSWERING_PORT=str(port_)))
    try:
        by_paths = json.loads(asked_.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        by_paths = ["no answer", (asked_.stderr or "")[-300:]]
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/landing?do=page" % port_, timeout=10)
        got_get = 200
    except urllib.error.HTTPError as e_:
        got_get = e_.code
    check("THE ANSWERING RELEASE'S LOCATIONS ARE ASKED AS ITS DOOR ANSWERS, ONE ASK: a real server's /landing?do=page asked through paths (a candidate's pass, its own process) and through "
          "landing (the supervisor) gives the same locations; the door refuses a GET 405, POST alone (%s)" % got_get,
          by_paths[1] is None and by_paths[0] == said_.get("locations") and bool(said_.get("locations")) and got_get == 405, (by_paths, got_get))
    found.stop()
    t0 = time.time()
    while time.time() - t0 < 15 and port_answers(port_):
        time.sleep(0.2)
    check("...and can end it: its pid gone, nothing left on the port", not found.alive() and not port_answers(port_))


def _handed_rig(check, tmp, py):
    """THE SETTINGS FILE IS HANDED DOWN WHOLE, READ BACK FROM REAL PROCESSES: a release is started by the supervisor of the version before it, so the
    first landing of a new setting starts a release from a supervisor with no name for it. An .env with a line no version knows, and APP_ADDRESS beside
    it: the release, the one beside it and the warm hold both; a candidate's world holds neither. What the
    supervisor names for a child (its ORCHARD_ words, its standing, its grant) and what its own environment gives are never replaced by a line."""
    live = tmp / "handed"
    live.mkdir(parents=True, exist_ok=True)
    lines = {"APP_ADDRESS": "0.0.0.0", "A_SETTING_NO_VERSION_KNOWS": "given", "HANDED_RIG_ENV": "from-the-file", "PYTHONUTF8": "0",
             "ORCHARD_LOCAL": "from-the-file", "ORCHARD_SUP_PID": "from-the-file", "ORCHARD_PRIORITY": "from-the-file", "ORCHARD_GRANT": ",".join(SERVER_GRANT),
             "ORCHARD_ANSWERING_PORT": "from-the-file", "ORCHARD_NOW": "from-the-file"}
    (live / ".env").write_text("# the machine's settings\n\n" + "".join("%s=%s\n" % kv for kv in lines.items()), encoding="utf-8")
    os.environ["HANDED_RIG_ENV"] = "from-the-environment"
    utf8 = os.environ.pop("PYTHONUTF8", None)               # a word the warm names, given by the file and not by this environment

    class V(Versions):
        def folder(self, sha):
            d = tmp / "handed_versions" / sha
            (d / "app").mkdir(parents=True, exist_ok=True)
            return d
    v = V(live, Log("rig"), 4242)
    v.port = a_port()
    try:
        envs = {"the release on the user's port": Versions.child(v, "hhh", a_port(), True).environ(), "a release beside it": Versions.child(v, "hhh", a_port(), False).environ(),
                "the warm": v._warm_env(), "a candidate's world read": v._world_env(ORCHARD_ANSWERING_PORT=str(v.port)),
                "a candidate's pass": v._fill_env(tmp / "handed_fill")}
    finally:
        os.environ.pop("HANDED_RIG_ENV", None)
        if utf8 is not None:
            os.environ["PYTHONUTF8"] = utf8
    ask = "import json, os; print(json.dumps({n: os.environ.get(n) for n in %r}))" % (sorted(lines),)
    seen = {}
    for what, kid_env in envs.items():
        r = subprocess.run([py, "-c", ask], cwd=str(tmp), env=kid_env, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
        seen[what] = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else "exit %d: %s" % (r.returncode, (r.stderr or "")[-200:])
    givers = ("the release on the user's port", "a release beside it", "the warm")
    worlds = ("a candidate's world read", "a candidate's pass")
    check("THE SETTINGS FILE IS HANDED DOWN WHOLE: the releases a landing starts and the warm hold a line no version has a name for, and APP_ADDRESS beside it",
          all(isinstance(seen[w], dict) and seen[w]["APP_ADDRESS"] == "0.0.0.0" and seen[w]["A_SETTING_NO_VERSION_KNOWS"] == "given" for w in givers), {w: seen[w] for w in givers})
    check("A CANDIDATE'S WORLD HOLDS NO LINE OF THE FILE, ONE THIS VERSION HAS NO NAME FOR INCLUDED: it is built from the machine's data alone, not by taking known names out",
          all(isinstance(seen[w], dict) and seen[w]["APP_ADDRESS"] is None and seen[w]["A_SETTING_NO_VERSION_KNOWS"] is None and seen[w]["PYTHONUTF8"] == "1" for w in worlds), {w: seen[w] for w in worlds})
    grant = lambda words: ",".join(sorted(words)) if words else None
    named_ = {"the release on the user's port": (str(paths.LOCAL), "4242", env.FOREGROUND, grant(SERVER_GRANT), None),
              "a release beside it": (str(paths.LOCAL), "4242", env.BACKGROUND, grant(SERVER_GRANT), None),
              "the warm": (str(paths.LOCAL), os.environ.get("ORCHARD_SUP_PID"), env.BACKGROUND, None, str(v.port)),
              "a candidate's world read": (str(paths.LOCAL), os.environ.get("ORCHARD_SUP_PID"), env.BACKGROUND, None, str(v.port)),
              "a candidate's pass": (str(paths.LOCAL), os.environ.get("ORCHARD_SUP_PID") or procs.said(procs.me()), env.BACKGROUND, grant((paths.NEW, paths.KEPT_WORD)), str(v.port))}
    got_ = {w: (s_["ORCHARD_LOCAL"], s_["ORCHARD_SUP_PID"], s_["ORCHARD_PRIORITY"], s_["ORCHARD_GRANT"], s_["ORCHARD_ANSWERING_PORT"]) if isinstance(s_, dict) else s_ for w, s_ in seen.items()}
    check("NO LINE OF THE FILE REPLACES WHAT THE SUPERVISOR NAMES OR HOLDS: each child's ORCHARD_ words, standing and grant are the supervisor's, an ORCHARD_ word it names none reaches no child, "
          "the warm's own words stand over the file's, and a name the supervisor's environment gives is read from there, as settings.get reads it",
          got_ == named_ and all(isinstance(s_, dict) and s_["ORCHARD_NOW"] == os.environ.get("ORCHARD_NOW") and s_["HANDED_RIG_ENV"] == "from-the-environment" for s_ in seen.values())
          and seen["the warm"]["PYTHONUTF8"] == "1", {w: (got_[w], named_[w]) for w in seen if got_[w] != named_[w]} or seen)


def _first_landing_rig(check, tmp, py):
    """THE FIRST LANDING OF A NEW SETTING, AT A REAL SERVER: a release started through Versions.child by a supervisor whose settings module has no name
    for APP_ADDRESS or RECORDING_HOURS (the version before them), from an .env giving APP_ADDRESS=0.0.0.0 and RECORDING_HOURS=0, answers at that address - at
    127.0.0.1 and at the computer's network address - on its own port and on the front port; and its rings' first turn at its start, with nobody
    posting, leaves nothing of what its state's frame ring and the machine's video ring held. (Its environment is _handed_rig's.)"""
    import gzip
    import rig_release
    import ring
    live, data = tmp / "first_landing", tmp / "first_landing_local"
    live.mkdir(parents=True, exist_ok=True)
    (live / ".env").write_text("APP_ADDRESS=0.0.0.0\nRECORDING_HOURS=0\n", encoding="utf-8")

    class V(Versions):
        def folder(self, sha):
            return HERE.parent

        def machine_data(self):
            return {"ORCHARD_LOCAL": str(data), "ORCHARD_STATE": str(data / "state")}   # the rig's own machine: its data, and a state of its own for the release
    pidf = sup_dir() / "supervisor.pid"
    sup_dir().mkdir(parents=True, exist_ok=True)
    fileio.write_text(pidf, procs.said(procs.me()))                  # this rig stands as the supervisor its pid file names
    v = V(live, Log("rig"), procs.said(procs.me()), front=a_port())
    port = a_port()
    names_was = settings.NAMES
    settings.NAMES = tuple(n for n in names_was if n not in ("APP_ADDRESS", "UPDATES_FROM", "RECORDING_HOURS"))   # the settings module of the version before these settings
    try:
        ch = Versions.child(v, "first", port, True)
    finally:
        settings.NAMES = names_was
    ch.argv = rig_release.as_it_is(*ch.argv[2:], "--compute-off")    # the release as Versions.child builds it, its compute children aside and its commit a hand one
    at = subprocess.run([py, "-c", "import json, paths; print(json.dumps([str(paths.STATE), str(paths.RING)]))"], cwd=str(ROOT / "library"), env=ch.environ(),
                        capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    state, machine_ring = [Path(x_) for x_ in json.loads(at.stdout.strip().splitlines()[-1])]
    now_ = int(time.time() * 1000)
    ring.write("brw", gzip.compress(b"{}"), page="p", now_ms=now_ - 60000, state=state, hours=4)          # what the rings held while the machine kept four hours
    ring.video_write("mch", "%d-10000.mp4" % (now_ - 70000), b"\x00\x00\x00\x18ftypisom" + b"\x00" * 100, now_ms=now_ - 60000, local=machine_ring, hours=4)
    held_before = sorted(p_.name for p_ in list(ring.root(state).rglob("*")) + list(ring.video_root(machine_ring).rglob("*")) if p_.is_file())
    try:
        net = [a_ for a_ in socket.gethostbyname_ex(socket.gethostname())[2] if not a_.startswith("127.")][:1]
    except OSError:
        net = []

    def answers_at(host, port_):
        try:
            socket.create_connection((host, port_), timeout=2).close()
            return True
        except OSError:
            return False
    ch.start()
    try:
        t0 = time.time()
        while time.time() - t0 < 120 and landing.ask(port, "/ping", timeout=2).status == 0 and ch.alive():
            time.sleep(0.3)
        up = landing.ask(port, "/ping", timeout=5).status == 204
        at_ = {h_: (answers_at(h_, port), answers_at(h_, v.front)) for h_ in ["127.0.0.1"] + net}
        check("THE FIRST LANDING OF A NEW SETTING ANSWERS AT ITS ADDRESS: a real release started through Versions.child by a supervisor whose settings have no name for APP_ADDRESS, "
              "from an .env giving APP_ADDRESS=0.0.0.0, answers on its own port and on the front port at 127.0.0.1 and at the computer's network address",
              up and bool(net) and all(a_ == (True, True) for a_ in at_.values()), (up, at_, (logs_dir() / "server.crash.log").read_text(encoding="utf-8", errors="replace")[-400:] if not up and (logs_dir() / "server.crash.log").exists() else ""))
        left_ = sorted(p_.name for p_ in list(ring.root(state).rglob("*")) + list(ring.video_root(machine_ring).rglob("*")) if p_.is_file())
        check("A MACHINE SET TO KEEP NOTHING HOLDS NOTHING FROM ITS START: with RECORDING_HOURS=0 handed down and nobody posting, the release's first turn leaves no frame, no segment and no "
              "browser's or machine's record of what its rings held", len(held_before) == 4 and left_ == [], (held_before, left_))
    finally:
        ch.stop()
        pidf.unlink()


def _world_for_rig(check, tmp, py):
    """THE WORLD A CANDIDATE'S CODE READS, MADE BY THE MACHINE BEFORE ITS GATE: the fill's environment read back from a real process in a second
    checkout naming another world (what it holds, its kept root, no vendor key), and the supervisor's decisions on what --stands says."""
    global SAID_EVERY, STANDS_LIMIT
    import http.server
    import shutil
    hand = tmp / "worlds"
    cand = hand / "candidate"
    for d_ in ("app", "library"):
        shutil.copytree(HERE.parent / d_, cand / d_, ignore=shutil.ignore_patterns("__pycache__"))
    _another_builder(cand)
    data = hand / "local"
    bare = {k_: v_ for k_, v_ in settings.without(os.environ).items() if not k_.startswith("ORCHARD_")}
    said_at = lambda code: json.loads(subprocess.run([py, str(code / "library" / "paths.py"), "--locations"], capture_output=True, text=True, timeout=120,
                                                     env=dict(bare, ORCHARD_LOCAL=str(data))).stdout)
    theirs, mine = said_at(HERE.parent), said_at(cand)                          # each code's own word: the answering code's, and the candidate's (another builder)

    class Page(http.server.BaseHTTPRequestHandler):                            # THE ANSWERING RELEASE'S PAGE AS serve.py ANSWERS IT: /landing in a POST alone, a GET refused 405 (Allow: POST)
        def do_GET(self):
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps({"page": "p", "grant": sorted(SERVER_GRANT), "locations": {n_: v_[0] for n_, v_ in theirs.items()}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a_):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    class V(Versions):
        def machine_data(self):
            return {"ORCHARD_LOCAL": str(data)}

        def machine_env(self):
            return dict(self.machine_data(), POLYGON_API_KEY="a-key-the-supervisor-holds", SEC_CONTACT="a-contact-the-supervisor-holds")
    v = V(tmp, Log("rig"), 1)
    v.port = srv.server_address[1]
    pidf = sup_dir() / "supervisor.pid"
    fileio.write_text(pidf, procs.said(procs.me()))                          # this rig stands as the supervisor its pid file names
    ask = ("import json, sys; sys.path.insert(0, %r); import paths, polygon_fetch as pf, sec\n"
           "try:\n    k = pf.key()\nexcept RuntimeError as e:\n    k = 'none: ' + str(e)[:40]\n"
           "try:\n    k += ' ' + sec.contact()\nexcept RuntimeError as e:\n    k += ' none: ' + str(e)[:40]\n"
           "print(json.dumps([sorted(paths.grant()), sorted(n for n in paths.locations() if paths.holds(n)), str(paths.KEPT), k]))")
    held_by = lambda code: subprocess.run([py, "-c", ask % str(code / "library")], cwd=str(code / "app"), env=v._fill_env(hand / "fill_state"), capture_output=True, text=True, timeout=180)
    r, r_same = held_by(cand), held_by(HERE.parent)                          # a candidate of another builder; one of the answering code's own builder
    pidf.unlink()
    srv.shutdown()
    read_ = lambda r_: json.loads((r_.stdout or "[]").strip().splitlines()[-1]) if (r_.stdout or "").strip() else (r_.stderr or "")[-300:]
    got, got_same = read_(r), read_(r_same)
    check("A CANDIDATE'S PASS HOLDS ITS OWN WORLD AND NOTHING SHARED, AND NO VENDOR KEY, READ BACK FROM A REAL PROCESS: a checkout of another builder names a world of its own "
          "(world.location: the builder's id), and the fill's environment holds that world and the kept root - not the store, the archive, the caches, the ledgers or the saved work - and holds no key "
          "to the vendor and no filings contact although the supervisor holds both; a checkout of the answering code's builder names the answering world, and the same environment holds "
          "the kept root alone - the door refuses it the answering world",
          theirs["world"][0] != mine["world"][0] and Path(theirs["world"][0]).parent == Path(mine["world"][0]).parent == (data / "derived" / "worlds").resolve()
          and isinstance(got, list) and got[0] == ["kept", "new"] and got[1] == ["kept root", "world"] and Path(got[2]) == (data / "derived").resolve() and got[3].startswith("none: ") and got[3].count("none: ") == 2
          and isinstance(got_same, list) and got_same[1] == ["kept root"], (got, got_same, theirs.get("world"), mine.get("world")))
    said_, filled = [], []
    own, other = theirs["world"][0], mine["world"][0]                           # the answering code's world and the candidate's, as each code names it

    class W(Versions):
        theirs = own

        def folder(self, sha):
            return tmp / "worlds" / sha

        def answering_folder(self):
            return tmp / "worlds" / "answering"

        def _answering_world(self):
            return self.theirs
    w = W(tmp, Log("rig"), 1)
    reads = {}
    R, R2 = {"the store's sessions moved": 1.0, "archive": "2026-12-11"}, {"the store's sessions moved": 2.0, "archive": "2026-12-11"}
    verdicts = {"new-ok": {"stands": True, "read": R}, "new-moved": {"stands": True, "read": R}, "new-clock": {"stands": True, "read": R},
                "new-own": {"stands": False, "why": "matrix: its records reach moved from its last candle", "read": R},
                "new-waits": {"stands": False, "behind": "the cache it reads is behind its writer: the ledger's holder has not seen its newest sessions of 1 ticker(s)", "read": R},
                "new-bad": {"stands": False, "error": "IndexError: a fault of its own build", "why": "facts: no facts yet", "read": R},
                "new-ended": {"stands": False, "ended": "its pass ended with exit 1 and said nothing of what it saw: Traceback"}}
    w._stands = lambda d, *_words, **_said: reads[d.name].pop(0) if reads[d.name] else {"stands": False, "why": "read more often than the rig gave"}
    w._fill = lambda d, sha, said: (filled.append(sha), said("making the world this code reads, 18 s so far: the pass: build, 812 of 24,875 securities identified, about 9 min"), verdicts.get(sha, {"stands": False, "error": "a pass run where none may be", "read": R}))[2]
    up = {"stands": True, "world": own}
    no = lambda why="facts: no facts yet", read=R: {"stands": False, "why": why, "world": other, "read": read}
    reads.update({"current": [{"stands": True, "world": own}], "behind": [{"stands": False, "why": "facts: the store's sessions moved", "world": own}],
                  "unknown": [no()], "unsettled": [no()],
                  "new-ok": [no(), {"stands": True, "world": other, "read": R}],
                  "new-moved": [no(), no("facts: the store's sessions moved", R2)],
                  "new-clock": [no(), no("matrix: its records reach moved from its last candle", R)], "new-own": [no(), no("matrix: its records reach moved from its last candle", R)],
                  "new-waits": [no(), no()], "new-bad": [no(), no()], "new-ended": [no(), no()],
                  "answering": [{"stands": False, "why": "facts: the store's sessions moved", "world": own}] + [up] * 7})
    out, waits = {}, {}
    cases = ("current", "behind", "unknown", "unsettled", "new-ok", "new-moved", "new-clock", "new-own", "new-waits", "new-bad", "new-ended")
    for k_ in cases:
        w.theirs = None if k_ == "unknown" else own
        out[k_] = w.world_for(k_, said_.append)
        waits[k_] = (w.waiting or {}).get("why")
    check("THE WORLD A CANDIDATE'S CODE READS IS MADE BY THE MACHINE BEFORE ITS GATE, AND A HOLD NEEDS EVIDENCE OF THE CANDIDATE'S OWN FAULT: a world that stands is a read "
          "and nothing more; one behind at the answering code's location - the same builder, the location being the builder's id - waits for that code's refresh; "
          "the answering release not saying its world is a wait; one of its own (another builder's folder) is made by "
          "its own pass only while the answering code's own world stands (else a wait, no pass), said as it goes, and judged on the supervisor's own read after it - "
          "standing, it goes on; its pass saying it stood while what it read moved before the read after (the store's sessions at a close), a wait; its pass saying it stood "
          "and the read after not, on equal reads (a candle's end passing, by the clock), a wait; its own read not standing on equal reads, held; its pass waiting on "
          "what it reads, a wait; its pass raising on what did not move, or its process ending without a word, held in its words; every wait said where a person looks "
          "and gone when it ends",
          out == {"current": True, "behind": False, "unknown": False, "unsettled": False, "new-ok": True, "new-moved": False, "new-clock": False, "new-own": False, "new-waits": False, "new-bad": False, "new-ended": False}
          and filled == ["new-ok", "new-moved", "new-clock", "new-own", "new-waits", "new-bad", "new-ended"] and sorted(set(w.held) & set(out)) == ["new-bad", "new-ended", "new-own"]
          and "a fault of its own build" in w.held.get("new-bad", {}).get("why", "")
          and "said nothing of what it saw" in w.held.get("new-ended", {}).get("why", "")
          and "its refresh brings it up" in (waits["behind"] or "") and "did not say the world it reads" in (waits["unknown"] or "") and "own world does not stand" in (waits["unsettled"] or "")
          and "moved while it ran" in (waits["new-moved"] or "") and "or the clock moved" in (waits["new-clock"] or "") and "its records reach moved" in w.held.get("new-own", {}).get("why", "") and "the cache it reads is behind" in (waits["new-waits"] or "")
          and waits["current"] is None and waits["new-ok"] is None and waits["new-bad"] is None and w.waiting is None
          and said_.count("making the world this code reads, 18 s so far: the pass: build, 812 of 24,875 securities identified, about 9 min") == 7 and not reads["answering"], (out, filled, w.held, waits, reads["answering"]))
    now_f = datetime.datetime(2026, 12, 15, 10, 0, 0)
    at_f = lambda secs_: (now_f - datetime.timedelta(seconds=secs_)).isoformat(timespec="seconds")
    work_f = [{"work": "the pass", "since": at_f(600), "step": "build", "count": {"done": 812, "total": 24875, "unit": "securities identified", "since": at_f(18)}},
              {"work": "the universes' cube at one week", "since": at_f(600), "step": "laying from nothing", "count": {"done": 1000, "total": 2455, "unit": "names", "since": at_f(600)}},
              {"work": "the saved strategies' books", "since": at_f(30), "step": None, "count": None}]
    said_f = fill_said(work_f, 620.0, now_f)
    check("...and what a person reads of a fill under way is every piece of its work in the status's one order, each by one rule: its step, its count and "
          "the time left at THAT COUNT's rate (the pass's build counted from its own beginning, 18 s ago, not the piece's 600 s), a piece with no count since when; "
          "no status yet: starting; none under way: nothing",
          said_f == "making the world this code reads, 620 s so far: the pass: build, 812 of 24,875 securities identified, about 9 min; "
                    "the universes' cube at one week: laying from nothing, 1,000 of 2,455 names, about 15 min; the saved strategies' books: since 09:59:30"
          and fill_said(None, 4.0) == "making the world this code reads, 4 s so far: starting" and fill_said([], 4.0) == "making the world this code reads, 4 s so far: nothing under way", said_f)

    silent = tmp / "worlds" / "silent"
    (silent / "app").mkdir(parents=True, exist_ok=True)
    (silent / "app" / "refresh.py").write_text("import json, time\ntime.sleep(2.0)\nprint(json.dumps({'stands': True}))\n", encoding="utf-8")
    every_was, limit_was, heard = SAID_EVERY, STANDS_LIMIT, []
    SAID_EVERY = 0.3
    try:
        v_silent = Versions._fill(w, silent, "e" * 40, heard.append)
        slow_sha, seen_s, told_s = "5" * 40, [], []
        slow = tmp / "worlds" / slow_sha
        shutil.copytree(silent, slow)
        code_s = Code(tmp, Log("rig"), "origin", gate_cmds=[])
        code_s.versions = W(tmp, Log("rig"), 1)
        code_s.said = lambda words: (told_s.append(words), Code.said(code_s, words))
        t_s = threading.Thread(target=lambda: seen_s.append(code_s.world_for(slow_sha)), daemon=True)
        t_s.start()
        while t_s.is_alive():                                    # what a person reads of it, as the status serves it
            seen_s.append(code_s.status()["under_way"])
            t_s.join(0.1)
        mute_sha, mute_fills, stood_m = "7" * 40, [], set()
        mute = tmp / "worlds" / mute_sha
        (mute / "app").mkdir(parents=True)
        (mute / "app" / "refresh.py").write_text("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(45)', '%s'])\ntime.sleep(45)\n" % mute_sha, encoding="utf-8")
        STANDS_LIMIT = 3.0
        code_m = Code(tmp, Log("rig"), "origin", gate_cmds=[])
        code_m.versions = W(tmp, Log("rig"), 1)
        code_m.versions._fill = lambda *_a: mute_fills.append(1) or {}
        went_m, t0_m = [], time.time()
        t_m = threading.Thread(target=lambda: went_m.append(code_m.world_for(mute_sha)), daemon=True)
        t_m.start()
        while t_m.is_alive():
            stood_m |= {p_ for p_ in procs.tree(procs.me()) if mute_sha in (procs.command(p_) or "")}
            t_m.join(0.1)
        secs_m, left_m = time.time() - t0_m, procs.alive(list(stood_m))
    finally:
        SAID_EVERY, STANDS_LIMIT = every_was, limit_was
    import types
    vs = sup_dir() / "versions"
    for n_ in ("l" * 12, "a" * 12, "b" * 12):
        (vs / n_).mkdir(parents=True, exist_ok=True)
    sw = Versions(tmp, Log("rig"), 1)
    sw.current = types.SimpleNamespace(cwd=str(vs / ("l" * 12) / "app"))
    sw.asked = "a" * 40
    sw._sweep_folders()
    after_red = sorted(d_.name for d_ in vs.iterdir())
    sw.held["a" * 40] = {"at": now_s(), "why": "a rig's"}
    sw._sweep_folders()
    after_held = sorted(d_.name for d_ in vs.iterdir())
    check("A CANDIDATE'S VERSION FOLDER STAYS WHILE ITS WORLD WAS THE LAST ASKED FOR, AND GOES WHEN IT IS NOT: the folder the answering release reads and the last "
          "candidate's stay at the look, another candidate's (its gate red, another asked since) goes; the last candidate held, its folder goes too",
          after_red == ["a" * 12, "l" * 12] and after_held == ["l" * 12], (after_red, after_held))
    lines_s = [ln for ln in Log("gate").path.read_text(encoding="utf-8").splitlines() if slow_sha[:7] in ln]
    words_s = {u["said"] for u in seen_s if isinstance(u, dict) and "said" in u}
    check("A CANDIDATE'S WORLD THAT TAKES TIME TO READ SAYS SO: while its code reads whether it stands the status names the world it reads and the commit, its seconds counting; "
          "the gate's log has it begun and ended with its seconds; nothing is under way after it",
          seen_s[-1] is True and len(told_s) >= 3 and words_s and words_s <= set(told_s) and all(re.match(r"reading whether the world this code reads stands, [0-9]+ s so far$", w_) for w_ in told_s)
          and all(u is None or (u["what"], u["sha"]) == ("the world it reads", slow_sha) for u in seen_s[:-1]) and code_s.under_way is None
          and len(lines_s) == 2 and re.search(r"stands, read in [0-9]+ s$", lines_s[1]), (seen_s[-3:], told_s, lines_s, code_s.under_way))
    lines_m = [ln for ln in Log("gate").path.read_text(encoding="utf-8").splitlines() if mute_sha[:7] in ln]
    wait_m = (code_m.versions.waiting or {}).get("why") or ""
    after_m = fill_judged({"stands": True, "read": R}, {"stands": None, "why": "w", "world": None})
    check("A CODE THAT NEVER SAYS WHETHER ITS WORLD STANDS IS ENDED AND SAID: when its time is up it and what it started are gone, and its commit WAITS - not known is no evidence of its "
          "own fault, so nothing is held and no pass is made on it; the status says it is not known, and why, and the gate's log too; not said after its own pass, a wait again",
          went_m == [False] and secs_m < 40 and len(stood_m) >= 2 and not left_m and not mute_fills and mute_sha not in code_m.versions.held and code_m.under_way is None
          and wait_m == "the world this code reads is not known to stand (its code had not said so within 3 s and was ended)" and len(lines_m) == 2 and "is not known to stand" in lines_m[1]
          and after_m[0] is False and "is not known" in after_m[1], (went_m, secs_m, stood_m, left_m, mute_fills, wait_m, lines_m, after_m))
    check("...and what a person reads of it moves while the pass is silent: a pass that says nothing for two seconds is read again and again, its seconds counting",
          v_silent == {"stands": True} and len(set(heard)) >= 3 and all("so far" in h_ for h_ in heard), (v_silent, heard))

def _another_builder(code):
    """A HAND CANDIDATE OF ANOTHER BUILDER: its copy of the confirmed corrections (curated facts in git the facts' build reads, so a part of its
    builder) holding one more line - its world is its own folder by its own code's word (world.location), never a folder spelled here."""
    cf = code / "library" / "data" / "corrections.json"
    cf.write_bytes(cf.read_bytes() + b"\n")


_HAND_WORLD = """import sys; sys.path.insert(0, sys.argv[1]); import json, ingest, identity as idn, index_list as ixl, world
from pathlib import Path
import datetime as dt
step, hand = sys.argv[2], Path(sys.argv[3])
cal = ingest.calendar()
if step == "make":                                        # BBB's price leaps forty-fold three sessions from the end; the newest session not posted yet
    hand.write_text(json.dumps({"leap": cal[-3]}))
fk = ingest._Fake(cal, tickers=("AAA", "BBB"))
fk.post_split = {"BBB": {"from": json.loads(hand.read_text())["leap"], "factor": 40.0}}
if step == "make":
    fk.unposted = {cal[-1]}
ingest.sync(fetch=fk, now=dt.datetime.now() + dt.timedelta(seconds=0 if step == "make" else ingest.UNPOSTED_COOLDOWN + 1))   # every step brings the archive to the hand vendor's now: a session settled since, or answered not posted, is asked
if step == "make":
    hand.write_text(json.dumps(dict(json.loads(hand.read_text()), tail=ingest.store_status()["tail"])))   # what every other process reads of the newest session: the feed's answer on record, or not settled yet
if step == "make":
    ixl.refresh(ixl.Hand({ixl.PAGES["members"]: (1, 1, ixl.members_page([("AAA", "AAA Corp", "Energy", "1"), ("BBB", "BBB Corp", "Energy", "2")])),
                          ixl.PAGES["changes"]: (2, 1, ixl.changes_page([("January 3, 2020", "AAA", "AAA Corp", "", "")]))}))
sess = ingest.sessions()
if step == "unlaid":                                      # the store's own record of what it laid, at every size, gone: its files are short of the archive's replies
    for p_ in Path(ingest.places()[1]).glob("*/@market.json"):
        p_.unlink()
pr = {t: ([sess[int(j)] for j in jx], c.tolist()) for t, (jx, c) in world._priced(sess, None, lambda *a: None)[0].items()} if step != "unlaid" else {}
short = {"make": {"AAA": 2, "BBB": 4}, "ledger": {"BBB": 0}}.get(step, {})   # the ledger's holder: AAA two sessions short (a quiet stretch), BBB four (across its leap), then BBB brought up
hist = {t: [(sess[0], {"figi": "F-" + t, "cik": str(i + 1), "name": t + " Corp"})] for i, t in enumerate(sorted(pr))}
idn.sync({t: (pr[t][0][:len(pr[t][0]) - n], pr[t][1][:len(pr[t][1]) - n]) for t, n in short.items()}, idn._FakeIdentity(hist), sess) if short else None
if step == "cube":                                        # the answering world's refresh lays a universes' cube for a reader that asked it: the world built, the cube at a size of its own
    z = world.XT.size_named(1, "week")
    world.build(log=lambda *a: None, holds=lambda *names: "cache" not in names)   # the cache as the hand holder left it: no vendor asked
    r = world.keep_cube(z, log=lambda *a: None)
    hand.write_text(json.dumps(dict(json.loads(hand.read_text()), size_laid=z, laid=r["laid"], lacking=r["lacking"])))
"""


def _fill_rig(check, tmp, py):
    """A CANDIDATE'S OWN PASS, RUN FOR REAL: app/refresh.py --fill in a second checkout naming another world, on a hand machine (a whole calendar of a hand
    vendor's store, the S&P list's pages, an identity ledger kept by a hand holder), read back from the files: it writes only what it holds, waits on
    what it reads while that is behind its writer, and stands when it is not."""
    import http.server
    import shutil
    hand = tmp / "fill_hand"
    cand = hand / "candidate"
    for d_ in ("app", "library"):
        shutil.copytree(HERE.parent / d_, cand / d_, ignore=shutil.ignore_patterns("__pycache__"))
    _another_builder(cand)
    root = hand / "machine"
    bare = {k_: v_ for k_, v_ in settings.without(os.environ).items() if not k_.startswith("ORCHARD_")}
    henv = dict(bare, ORCHARD_LOCAL=str(root / "local"), ORCHARD_DATA=str(root / "data"), ORCHARD_COMPUTER=str(root / "computer"), ORCHARD_STATE=str(root / "state"))

    def holder(step):                                     # the hand machine's writers: what the refresh holding every word does there
        r_ = subprocess.run([py, "-c", _HAND_WORLD, str(HERE.parent / "library"), step, str(hand / "hand.json")], capture_output=True, text=True, timeout=900, env=henv)
        if r_.returncode != 0:
            raise RuntimeError("the hand machine's %s: %s" % (step, (r_.stderr or r_.stdout)[-600:]))
    holder("make")
    loc = lambda code: json.loads(subprocess.run([py, str(code / "library" / "paths.py"), "--locations"], capture_output=True, text=True, timeout=60, env=henv).stdout)
    theirs, mine = loc(HERE.parent), loc(cand)

    busy = [True]                                         # the answering release's page, first not answering

    class Page(http.server.BaseHTTPRequestHandler):                            # THE ANSWERING RELEASE'S PAGE AS serve.py ANSWERS IT: /landing in a POST alone, a GET refused 405 (Allow: POST)
        def do_GET(self):
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if busy[0]:
                self.send_error(503)
                return
            body = json.dumps({"page": "p", "locations": {n_: v_[0] for n_, v_ in theirs.items()}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a_):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    class V(Versions):
        def machine_data(self):
            return {k_: henv[k_] for k_ in ("ORCHARD_LOCAL", "ORCHARD_DATA", "ORCHARD_COMPUTER")}

        def machine_env(self):
            return self.machine_data() | {"POLYGON_API_KEY": "a-key-the-supervisor-holds"}
    v = V(tmp, Log("rig"), 1)
    v.port = srv.server_address[1]
    owner = sorted(((Path(f_).resolve(), n_) for n_, (f_, _w, _k) in mine.items()), key=lambda x: -len(str(x[0])))
    held = {"world", "kept root"}                          # what the fill holds (its own rig reads it back: _world_for_rig)

    def tree():
        out = {}
        for dp, _dn, fn in os.walk(root):
            for f_ in fn:
                p_ = Path(dp) / f_
                st_ = p_.stat()
                out[p_.resolve()] = (st_.st_size, st_.st_mtime_ns)
        return out

    def outside(was, now):                                # every file changed, come or gone that is not under a location the fill holds
        moved = [p_ for p_ in set(was) | set(now) if was.get(p_) != now.get(p_)]
        return sorted(str(p_.relative_to(root)) for p_ in moved if next((n_ for f_, n_ in owner if p_.is_relative_to(f_)), None) not in held)

    def fill(sha):                                        # a real pass, judged by the supervisor's one rule on its own read after it
        was = tree()
        saw = v._fill(cand, sha, lambda words: None)
        moved = outside(was, tree())                      # what the pass wrote, before the supervisor's read: that read is named no kept, so what it computes is kept in the proving home (paths.PROVING_KEPT)
        went, words = fill_judged(saw, v._stands(cand))
        return went, words or "", moved

    def phase(step, sha):                                 # the hand machine's writers' step, then a real pass
        holder(step)
        return fill(sha)
    pidf = sup_dir() / "supervisor.pid"
    fileio.write_text(pidf, procs.said(procs.me()))       # this rig stands as the supervisor its pid file names
    try:
        c_world = Path(mine["world"][0])                  # the candidate's world, as its own code names it: another builder's folder
        facts = c_world / "facts.json"
        r0 = fill("9" * 40)
        busy[0] = False
        r1 = fill("8" * 40)                               # the hand machine made with its newest session not posted (or not settled yet): the archive one short of the calendar, the ledger behind
        tail1 = json.loads((hand / "hand.json").read_text())["tail"]
        import ingest                                     # the states' names, named once (ingest)
        no_facts01 = not facts.exists()
        r2 = phase("sync", "a" * 40)                      # the archive whole; the ledger behind
        no_facts2 = not facts.exists()
        holder("ledger")
        r3 = phase("unlaid", "b" * 40)                    # the ledger current; the store's files short of the archive
        no_facts3 = not facts.exists()
        r4 = phase("store", "c" * 40)                     # all current
        lines = Log("fill").path.read_text(encoding="utf-8", errors="replace") if Log("fill").path.exists() else ""
        st4 = v._stands(cand)
        holder("cube")                                    # the answering world holds a universes' cube its readers read
        hand5 = json.loads((hand / "hand.json").read_text())
        world_a = Path(theirs["world"][0])
        a_tree = lambda: {str(p_.relative_to(world_a)): (p_.stat().st_size, p_.stat().st_mtime_ns) for p_ in world_a.rglob("*") if p_.is_file()}   # the answering world: every file, its size and its time
        a_files = a_tree()
        st5a = v._stands(cand)                            # before the candidate's pass: its world holds no such cube
        import refresh as refresh_w
        import world as world_w
        work_w = sup_dir() / "fill" / ("d" * 12) / refresh_w.STATE_FILES["work"]   # the pass's work under way, the file the supervisor's own reader reads (_fill)
        world_was = world_w.WORLD
        world_w.WORLD = Path(mine["world"][0])            # THE CUBE'S LOCK IN THE CANDIDATE'S WORLD, as the world names it (cube_json): the lock its lay asks before it lays
        try:
            lock_w = world_w.cube_json(hand5.get("size_laid")).with_suffix(".lock")
        finally:
            world_w.WORLD = world_was
        seen_w, held_w, done_w = [], threading.Event(), threading.Event()

        def hold_w():                                     # THE LAY CANNOT MOVE WHILE THIS HOLDS ITS LOCK: its piece is born with its step, written before
            with fileio.FileLock(lock_w):                 # keep_cube asks the lock, so the entry stands in the file until this has read it
                held_w.set()
                t0_w = time.time()
                while not done_w.is_set() and time.time() - t0_w < 900:
                    try:
                        seen_w.extend(e_ for e_ in (fileio.read_json(work_w) or []) if e_["work"] == "the universes' cube at %s" % hand5.get("size_laid"))
                    except (OSError, ValueError):
                        pass
                    if seen_w:
                        break
                    done_w.wait(0.05)
        holder_w = threading.Thread(target=hold_w, name="the rig's holder of the candidate's cube lock", daemon=True)
        holder_w.start()
        held_w.wait(60)
        try:
            r5 = fill("d" * 40)
        finally:
            done_w.set()
            holder_w.join()
        st5 = v._stands(cand)
        a_after = a_tree()
    finally:
        pidf.unlink()
        srv.shutdown()
    check("A CANDIDATE'S OWN PASS THAT CANNOT READ THE ANSWERING RELEASE'S LOCATIONS SAYS SO AND IT WAITS, READ BACK FROM A REAL PROCESS: not knowing what is new, it holds "
          "nothing new and writes nothing - its words what the ask got (HTTP 503), so a person reading the status sees the cause",
          r0[0] is False and "did not say its locations" in r0[1] and "HTTP 503" in r0[1] and not r0[2], r0)
    check("A CANDIDATE'S OWN PASS READS THE NEWEST SESSION AS ITS WRITER LEFT IT, READ BACK FROM A REAL PROCESS: the session its vendor had not posted when its "
          "writer asked is awaiting the feed to every process (the ingest's record of the feed's answer), one closed and not settled is not expected - neither is a "
          "wait on the archive: the pass goes through the last session held and waits on what is behind its writer (the ledger), no facts, nothing written",
          r1[0] is False and "the archive it reads is behind" not in r1[1] and "the cache it reads is behind its writer" in r1[1] and no_facts01 and not r1[2]
          and [e_["state"] for e_ in tail1] in ([ingest.AWAITING], [ingest.NOT_SETTLED]), (r1, tail1))
    check("A CANDIDATE'S OWN PASS WAITS ON A LEDGER BEHIND THE STORE, READ BACK FROM A REAL PROCESS: a ticker whose record in the identity ledger stops before a leap "
          "in its newest sessions is the ledger's holder's to ask - the pass waits in words, writes no facts and nothing it does not hold (never facts whose newest "
          "candles belong to no security)",
          r2[0] is False and "the cache it reads is behind its writer" in r2[1] and "BBB" in r2[1] and no_facts2 and not r2[2], r2)
    check("...and on a store whose files are short of the archive's replies: the store's writer lays them - the pass waits in words and writes none of them",
          r3[0] is False and "the store it reads is behind its writer" in r3[1] and no_facts3 and not r3[2], r3)
    check("...and once all are current, IT STANDS: its world's facts and matrix made, its code says it stands, a quiet stretch past the ledger's last made in memory - "
          "and every file of the machine outside its world and the kept root (the store, the archive, the caches, the ledger, the saved work) is as it was; the store's "
          "files are left to their writer, said once",
          r4[0] is True and st4.get("stands") and facts.exists() and any(c_world.rglob("@world.json")) and not r4[2] and c_world != Path(theirs["world"][0])
          and "the store's files: not this process's to write" in lines, (r4, st4))
    z5 = hand5.get("size_laid")
    check("A CANDIDATE'S WORLD STANDS ONLY WITH THE CUBES THE ANSWERING WORLD HOLDS, READ BACK FROM REAL PROCESSES: the answering world holding a universes' cube at a size, "
          "the candidate's world does not stand before its pass (the size named, not laid yet); its own pass lays that cube in its own world and it stands, the count of "
          "names the store lacks said beside it; the answering world's files untouched and nothing outside what it holds written",
          z5 is not None and not st5a.get("stands") and ("the universes' cube at %s: not laid yet" % z5) in (st5a.get("why") or "")
          and r5[0] is True and st5.get("stands") and (st5.get("cubes") or {}).get(z5, {}).get("lacking") == hand5.get("lacking") and (st5.get("cubes") or {}).get(z5, {}).get("names", 0) > 0
          and any(c_world.rglob("@universes.json")) and a_files and a_files == a_after and not r5[2],
          (z5, st5a.get("why"), r5, st5.get("why"), st5.get("cubes"), hand5, len(a_files), len(a_after)))
    check("...AND ITS LAY IS SAID IN THE PASS'S WORK UNDER WAY WHILE IT LAYS, READ BACK FROM THE FILE THE SUPERVISOR READS (work.json): the cube's lock held by the "
          "rig before the pass, the lay cannot move; the file holds the cube's piece, laying from nothing, before the lay takes its lock",
          held_w.is_set() and len(seen_w) == 1 and seen_w[0]["step"] == "laying from nothing" and seen_w[0]["state"] is None, (z5, str(lock_w), seen_w))


def _selftest():
    global LOCAL, HOME, CRASH_WAIT, STORM_WINDOW, NIGHTLY_CAP
    import scratch
    import urllib.error
    import urllib.request
    fails = []

    def chk(name, cond):
        print(("PASS " if cond else "FAIL "), name)
        if not cond:
            fails.append(name)
    kid = subprocess.Popen([PY, "-c", "import subprocess, sys, time; sys.path.insert(0, %r); import procs; g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)']); print(procs.said(procs.of(g.pid)), flush=True); time.sleep(300)" % str(ROOT / "library")],
                           stdout=subprocess.PIPE, text=True)
    gp = procs.heard(kid.stdout.readline())
    kp = procs.of(kid.pid)
    r = rig_runs.run([PY, "-c", "import time; time.sleep(300)"], str(ROOT), dict(os.environ), 1)
    import procs as _procs
    _procs.kill_tree(kp)
    chk("A TIMED-OUT RIG IS ENDED WITH ITS WHOLE PROCESS TREE: a rig past its timeout answers exit 124 and says so; a child that spawned a grandchild leaves neither alive after kill_tree",
        r.returncode == 124 and "did not finish within 1 s" in r.stdout and not _procs.running(kp) and gp is not None and not _procs.running(gp))
    chk("A PUSH PROVES THE STEPS IT DECLARES (2026-10-31): no line - None (the gate refuses to guess); the parts of every commit's line, each once in "
        "order; all anywhere - all; none - rigs only (none beside a step: the step); the line read only at a line's start",
        proves(["a message without one"]) is None and proves(["x\nProves: sector rotation || kept connections\n", "Proves: kept connections||events: an S&P\n"])
        == "sector rotation || kept connections || events: an S&P" and proves(["Proves: a", "Proves: all"]) == "all" and proves(["Proves: none"]) == ""
        and proves(["Proves: none", "Proves: a"]) == "a" and proves(["it Proves: a"]) is None)

    def refusal(said):
        try:
            gate_suite(said, 2076.2)
        except RuntimeError as ex:
            return str(ex)
        return None
    chk("'PROVES: ALL' GOES TO THE NIGHTLY (2026-11-04): a push naming it is refused in those words, before a rig runs; a push naming no steps is refused as before; 'none' asks rigs only; "
        "named steps run alone",
        refusal("all") == PROVES_ALL_REFUSED and refusal("all").startswith("'Proves: all' goes to the nightly") and "name no suite steps" in refusal(None)
        and "Proves: all" not in refusal(None) and gate_suite("", 2076.2) is None and gate_suite("a || b", 2076.2)[0][:2] == ["--only", "a || b"])
    chk("THE GATE'S CAP IS THE SUITE'S MEASURED LENGTH AND AS LONG AGAIN (2026-11-04): the suite is told the cap and its process tree outlives it by the grace, so the suite says it ran out itself; "
        "nothing measured yet: the unmeasured budget",
        gate_suite("a", 2076.2)[0][2:] == ["--timeout", "4152"] and gate_suite("a", 2076.2)[1] == 4152 and gate_suite("a", None)[1] == _suite.SUITE_UNMEASURED and SUITE_GRACE > 0)
    chk("THE MEASURE IS A SUITE THAT FINISHED: a run that said its RESULT measures its own seconds; a run ended at its cap keeps the length measured before, so a hung night never raises the next cap",
        suite_length("PASS a\nRESULT: 1/1 passed", 2076.24, 1253.2) == 2076.2 and suite_length("PASS a\nFAIL the suite did not finish within 4152 s (84 steps logged)", 4152.0, 1253.2) == 1253.2
        and suite_length("", 4272.0, None) is None)
    nc = Code(ROOT, Log("rig"), "origin", gate_cmds=None)
    ran_ = []
    nc.moment = lambda: 5
    nc.run_nightly = lambda sha, mo: ran_.append((sha, mo)) or {"moment": mo}
    nc.head = nc.origin = "a" * 40
    nc.candidate_ahead, nc.nightly = False, {"moment": 4}
    first = nc.nightly_tick(every=0)
    nc.nightly = {"moment": 5}
    same = nc.nightly_tick(every=0)
    nc.nightly, nc.candidate_ahead = {"moment": 4}, True
    waiting = nc.nightly_tick(every=0)
    nc.candidate_ahead, nc.origin = False, "b" * 40
    behind = nc.nightly_tick(every=0)
    nc.origin, nc.moment_at = nc.head, 0.0
    nc.moment_at = __import__("time").time()
    soon = nc.nightly_tick(every=900)
    chk("THE WHOLE SUITE ONCE PER FROZEN MOMENT: it runs when the moment moved, the live code is current and no candidate waits - not at the same "
        "moment, not with a candidate waiting, not behind main, not before the next look",
        first == {"moment": 5} and ran_ == [("a" * 40, 5)] and same is None and waiting is None and behind is None and soon is None)

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (("  " + str(detail)) if detail and not cond else ""))
        if not cond:
            fails.append(name)

    tmp = Path(scratch.folder(prefix="orchard_sup_"))
    LOCAL = tmp / "local"
    HOME = tmp / "home"                                   # the app's own folders, made here: the door's transcripts
    py = sys.executable
    gitc = ["git", "-c", "user.email=rig@orchard", "-c", "user.name=rig"]

    def g(cwd, *args):
        return subprocess.run(gitc + list(args), cwd=str(cwd), capture_output=True, text=True, timeout=60)

    # (a) the code duty against a constructed origin and two clones
    origin = tmp / "origin.git"
    g(tmp, "init", "-q", "--bare", str(origin))
    g(origin, "symbolic-ref", "HEAD", "refs/heads/main")                 # a bare init points HEAD at master; the clone below must land on main
    A = tmp / "live"
    A.mkdir()
    g(A, "init", "-q")
    g(A, "checkout", "-q", "-b", "main")
    (A / "f.txt").write_text("one\n")
    g(A, "add", "."); g(A, "commit", "-q", "-m", "one")
    g(A, "remote", "add", "upstream", str(origin)); g(A, "push", "-q", "-u", "upstream", "main")   # THE REMOTE FOLLOWED IS THE SETTING'S NAME: the live checkout follows one named other than origin, so every fetch, ref, push and pull below proves it
    B = tmp / "other"
    g(tmp, "clone", "-q", str(origin), str(B))
    (B / "f.txt").write_text("two\n"); g(B, "commit", "-q", "-am", "two"); g(B, "push", "-q")
    slog = Log("rig")
    door_tr = transcripts_of(A) / "s1.jsonl"                 # the app's own folder for this project, made here (HOME is the rig's): the one place the door reads

    def said_line(obj, path=None):
        """One line appended to a transcript the rig writes; the byte it begins at."""
        path = path or door_tr
        path.parent.mkdir(parents=True, exist_ok=True)
        at = path.stat().st_size if path.exists() else 0
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")
        return at

    def now_z(shift=0.0):
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + shift))

    def accept_line(model, sha, cid="c", written=None, shift=0.0):
        return {"type": "assistant", "timestamp": now_z(shift), "message": {"id": "m_" + cid, "model": model, "content": [
            {"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": "python app/review.py accept %s" % (written or sha[:7])}}]}}

    def owner_line(text, shift=0.0, **marks):
        line = {"type": "user", "timestamp": now_z(shift), "turnPosition": {"promptIndex": 3}, "origin": {"kind": "human"}, "clientPlatform": "desktop_app",
                "message": {"role": "user", "content": text}}
        line.update(marks)
        return {k: v for k, v in line.items() if v is not None}

    def opened_by(obj, sha, path=None):
        """The line written and the pointer at it kept, as the supervisor keeps one once its line opens the door."""
        code.keep_record({"kind": "rig", "sha": sha, "transcript": str(path or door_tr), "offset": said_line(obj, path)})

    def rev(cwd, ref="HEAD"):
        return g(cwd, "rev-parse", ref).stdout.strip()
    green = [[py, "-c", "import sys; sys.exit(0)"]]
    red = [[py, "-c", "print('boom'); import sys; sys.exit(1)"]]
    code = Code(A, slog, "upstream", gate_cmds=green)
    sha_two = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_two), sha_two)
    landed = code.tick()
    check("green gate: the live checkout fast-forwarded to origin", landed and code.head == sha_two and (A / "f.txt").read_text() == "two\n", (code.head, sha_two))
    check("A BUILDER FINDS THE GATE'S TABLE FROM ITS WORKTREE, whatever state it stands on: the live checkout's own, asked of the gate's worktree and of the live checkout",
          rig_runs.machine_table(sup_dir() / "gate") == rig_runs.machine_table(A) == Path(A).resolve() / ".local" / "supervisor" / "rigs" and rig_table() == LOCAL / "supervisor" / "rigs", rig_runs.machine_table(A))
    check("the gate ran in a worktree of the live repo", code.gate[sha_two]["worktree"].startswith(str(sup_dir())) and code.gate[sha_two]["rigs"] == 1)
    stands = "import sys; sys.path.insert(0, %r); import env; s = env.standing_read(); print('standing', *s); sys.exit(0 if env.standing_of(*s) == %r else 1)"
    code.gate_cmds = [[py, "-c", stands % (str(ROOT / "library"), env.BACKGROUND)]]
    r_st = code.run_gate(sha_two)
    leaves = "import os, pathlib; p = pathlib.Path(os.environ[%r]) / 'makings' / 'taking.lock'; p.parent.mkdir(parents=True); p.write_text('x')"
    code.gate_cmds = [[py, "-c", "import sys; sys.exit(0)"], [py, "-c", leaves % "ORCHARD_COMPUTER"]]
    r_left = code.run_gate(sha_two)
    code.gate_cmds = [[py, "-c", leaves % "ORCHARD_LOCAL"]]
    r_left2 = code.run_gate(sha_two)
    code.gate_cmds = [[py, "-c", "import os, sys; sys.exit(0 if os.environ['ORCHARD_LOCAL'] != %r and os.environ['ORCHARD_COMPUTER'] != %r and 'ORCHARD_GRANT' not in os.environ else 1)" % (str(paths.LOCAL), str(paths.COMPUTER))]]
    r_own = code.run_gate(sha_two)
    check("A RIG IS A PROOF ON HAND-MADE THINGS, PROVEN WHERE THE GATE RUNS: after its whole rig list, run in order on one hand state, a file any rig left there - in the computer's home or "
          "the data root the gate handed it - is red, named; a gate's rigs stand on a hand state that is never this machine's (no data root, computer or grant of its own)",
          (not r_left["ok"]) and "the rigs left 1 file(s)" in r_left["tail"][0] and "computer/makings/taking.lock" in r_left["tail"][0] and r_left["rigs"] == 2
          and (not r_left2["ok"]) and "local/makings/taking.lock" in r_left2["tail"][0] and r_own["ok"], (r_left.get("tail"), r_left2.get("tail"), r_own.get("tail")))
    code.gate_cmds = green
    kid = Child("standing", [py, "-c", stands % (str(ROOT / "library"), env.BACKGROUND)], cwd=ROOT)
    kid.start()
    kid_code = kid.p.wait(timeout=60)
    check("A GATE STANDS AS THE LANDING'S, AND A CHILD AS THE MACHINE'S, WHOEVER RUNS THE SUPERVISOR: from this rig (a session's own when a session runs it: the idle class, low memory and I/O, "
          "which its children inherit) the gate's rig and a child read back below normal with normal memory and I/O - the supervisor names them, nothing is left to inheritance",
          r_st["ok"] and kid_code == 0, (r_st.get("tail"), kid_code, env.standing_read()))
    login_was = {n: os.environ.pop(n, None) for n in brokers.PAPER_LOGIN}
    os.environ.update({"IBKR_PAPER_USERNAME": "rig-user-zq51", "IBKR_PAPER_PASSWORD": "rig-pass-zq52"})   # invented: the paper login given, so the gateway is one of the children
    hours_was = os.environ.get("RECORDING_HOURS")
    try:
        os.environ["RECORDING_HOURS"] = "4"                        # a machine whose ring keeps four hours: the recorder is one of the children
        kids_ = default_children(ROOT, os.getpid(), None, trader=True)[1:]
        os.environ["RECORDING_HOURS"] = "0"
        kids_none = [k_.name for k_ in default_children(ROOT, os.getpid(), None, trader=True)[1:]]
        served_kids = json.dumps([k_.status() for k_ in kids_])               # what the status page serves of the children, while the login stands in this supervisor's environment
    finally:
        os.environ.pop("RECORDING_HOURS")
        if hours_was is not None:
            os.environ["RECORDING_HOURS"] = hours_was
        for n_, v_ in login_was.items():
            os.environ.pop(n_, None)
            if v_ is not None:
                os.environ[n_] = v_
    check("A RING THAT KEEPS NO HOURS HAS NO RECORDER: with RECORDING_HOURS=0 the supervisor starts every other child and not the screen recorder",
          kids_none == [k_.name for k_ in kids_ if k_.name != "capture"] and "capture" in [k_.name for k_ in kids_], (kids_none, [k_.name for k_ in kids_]))
    check("THE PAPER LOGIN GIVEN, THE GATEWAY IS A CHILD, and no value of the login is in what the status page serves of the children (their status: name, pid, argv, exits)",
          "gateway" in [k_.name for k_ in kids_] and not [v_ for v_ in ("rig-user-zq51", "rig-pass-zq52") if v_ in served_kids])
    stood_ = {k_.name: _stood(py, k_.environ()) for k_ in kids_}
    check("EVERY CHILD STANDS WHERE ITS KIND SAYS, READ BACK FROM A REAL PROCESS: each child the supervisor starts beside the release, its environment as the supervisor's own code builds it, "
          "started as a stand-in that loads env: the refresh, trader, backup, maker, gateway and capture in the background",
          stood_ == {"refresh": env.BACKGROUND, "trader": env.BACKGROUND, "backup": env.BACKGROUND, "maker": env.BACKGROUND, "gateway": env.BACKGROUND, "capture": env.BACKGROUND}, stood_)
    # A RIG IS A PROOF ON HAND-MADE THINGS; THE MACHINE'S DATA IS THE OWNER'S: each duty's grant as the supervisor names it, read back from a real process
    # (paths.grant) - and none for every process the supervisor names none, for a frozen one, for a stale starter or a supervisor no longer running
    pidf_ = sup_dir() / "supervisor.pid"
    fileio.write_text(pidf_, procs.said(procs.me()))                     # this rig stands as the running supervisor its pid file names
    machine_k, proving_k = str((LOCAL / "derived").resolve()), str((LOCAL / "proving" / "kept").resolve())
    by_duty = {k_.name: _granted(py, dict(k_.environ(), ORCHARD_LOCAL=str(LOCAL))) for k_ in kids_}
    check("EACH DUTY HOLDS THE GRANT THE SUPERVISOR NAMES WHERE IT NAMES THE DUTY, READ BACK FROM A REAL PROCESS: the refresh the world's data, the trader the books, the backup the saved work, "
          "the maker none of these, the gateway the books; every duty that keeps "
          "what it computes keeps it in the machine's kept root; the capture holds none and keeps in the proving home",
          by_duty == {"refresh": "kept,world|" + machine_k, "trader": "books,kept|" + machine_k, "backup": ",".join(sorted((paths.SAVED_WORK, paths.KEPT_WORD))) + "|" + machine_k, "maker": "kept|" + machine_k, "gateway": "books|" + proving_k,
                      "capture": "-|" + proving_k}, by_duty)
    refresh_ = next(k_ for k_ in kids_ if k_.name == "refresh")
    unknown_ = {}
    for case_, words_ in (("beside known words", "kept,world,nosuchword"), ("alone", "nosuchword,another")):
        r_ = subprocess.run([py, "-c", "import sys; sys.path.insert(0, %r); import paths; print(','.join(sorted(paths.grant())) or '-')" % str(ROOT / "library")], cwd=str(ROOT),
                            env=dict(refresh_.environ(), ORCHARD_LOCAL=str(LOCAL), ORCHARD_GRANT=words_), capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
        unknown_[case_] = (r_.returncode, r_.stdout.strip(), [ln_ for ln_ in r_.stderr.splitlines() if "does not know" in ln_])
    check("A GRANT WORD A PROCESS'S OWN CODE DOES NOT KNOW GRANTS NOTHING, READ BACK FROM A REAL PROCESS: named beside known words, the process is born, holds exactly the known ones and "
          "says the unknown word once on its stderr (its log); named alone, it holds none and says them once",
          unknown_ == {"beside known words": (0, "kept,world", ["paths: the grant names nosuchword, which this code does not know (its words: %s): not held" % ", ".join(paths.GRANT_WORDS)]),
                       "alone": (0, "-", ["paths: the grant names another, nosuchword, which this code does not know (its words: %s): not held" % ", ".join(paths.GRANT_WORDS)])}, unknown_)
    me_ = procs.me()
    wt_ = tmp / "gate_wt"
    none_ = {"a gate's rig": _granted(py, rig_env(wt_)), "the gate's suite and the nightly": _granted(py, landing_env(ORCHARD_LOCAL=str(LOCAL), ORCHARD_STATE=str(suite_state()))),
             "a duty frozen": _granted(py, dict(refresh_.environ(), ORCHARD_LOCAL=str(LOCAL), ORCHARD_NOW=str(int(time.time() * 1000) - 86400000))),
             "a stale starter": _granted(py, dict(refresh_.environ(), ORCHARD_LOCAL=str(LOCAL), ORCHARD_SUP_PID="%d@%d" % (me_.pid, me_.born - 1))),
             "a session's copy of a duty's words": _granted(py, dict(landing_env(ORCHARD_LOCAL=str(LOCAL)), ORCHARD_GRANT=",".join(SERVER_GRANT)))}
    fileio.write_text(pidf_, "%d@%d" % (me_.pid, me_.born - 1))       # the supervisor the pid file names no longer runs
    none_["a duty whose supervisor is gone"] = _granted(py, dict(refresh_.environ(), ORCHARD_LOCAL=str(LOCAL)))
    pidf_.unlink()
    check("A PROCESS THE SUPERVISOR NAMES NO GRANT HOLDS NONE AND KEEPS NOTHING IN THE MACHINE'S KEPT ROOT, READ BACK FROM A REAL PROCESS: a gate's rig (its data root, the saved work and the "
          "computer's home its hand state's), the gate's suite and the nightly, a duty's environment frozen, with a stale starter, under a supervisor that no longer runs, and a session that copies "
          "a duty's words without its supervisor's pid file",
          none_ == {k_: "-|" + (str((rig_runs.hand_state(wt_) / "local" / "proving" / "kept").resolve()) if k_ == "a gate's rig" else proving_k) for k_ in none_}, none_)
    # WHAT A HOLDER STARTS HOLDS WHAT IT HOLDS, WHILE IT RUNS AND IS ITS ANCESTOR: a real granted process (a duty, as the release is) whose supervisor
    # then goes; the child it starts after that (a compute child born in the seconds between two supervisors) holds its words and keeps where it keeps
    holder = ("import json, os, subprocess, sys; sys.path.insert(0, %r); import paths; print(json.dumps([sorted(paths.grant()), str(paths.KEPT), os.environ.get('ORCHARD_GRANT_BY')]), flush=True); "
              "sys.stdin.readline(); q = %r; r = subprocess.run([sys.executable, '-c', q], capture_output=True, text=True, timeout=60); print(r.stdout.strip() or r.stderr.strip()[-200:], flush=True); "
              "sys.stdin.readline()") % (str(ROOT / "library"), "import sys; sys.path.insert(0, %r); import paths; print(','.join(sorted(paths.grant())) or '-', paths.KEPT, sep='|')" % str(ROOT / "library"))

    def held_after_gone(kid_env):
        fileio.write_text(pidf_, procs.said(procs.me()))                 # its supervisor runs at its birth
        h_ = subprocess.Popen([py, "-c", holder], cwd=str(ROOT), env=kid_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        own = json.loads(h_.stdout.readline())
        fileio.write_text(pidf_, "%d@%d" % (me_.pid, me_.born - 1))      # ...and is gone: the pid file names a supervisor no longer running
        h_.stdin.write("\n")
        h_.stdin.flush()
        kid = h_.stdout.readline().strip()
        copied = _granted(py, dict(kid_env, ORCHARD_GRANT_BY=own[2])) if own[2] else None   # its environment, copied by a process outside its tree while it runs
        h_.stdin.write("\n")
        h_.stdin.flush()
        h_.wait(timeout=60)
        return own[0], kid, copied
    words_h, kid_h, copied_h = held_after_gone(dict(refresh_.environ(), ORCHARD_LOCAL=str(LOCAL)))
    fileio.write_text(pidf_, "%d@%d" % (me_.pid, me_.born - 1))
    words_n, kid_n, _c = held_after_gone(dict(landing_env(ORCHARD_LOCAL=str(LOCAL)), ORCHARD_GRANT="world,kept"))   # a starter that holds none, its words copied in
    pidf_.unlink()
    check("WHAT A HOLDER STARTS HOLDS WHAT IT HOLDS, READ BACK FROM REAL PROCESSES: a child started by a granted duty after that duty's supervisor has gone holds the duty's words "
          "and keeps in the machine's kept root; the same child under a starter that holds none holds none; the holder's environment copied by a process outside its tree holds none",
          words_h == ["kept", "world"] and kid_h == "kept,world|" + machine_k and copied_h == "-|" + proving_k and words_n == [] and kid_n == "-|" + proving_k,
          (words_h, kid_h, copied_h, words_n, kid_n))
    stood_ = {"the nightly suite": _stood(py, landing_env()), "a gate's suite": _stood(py, dict(landing_env(), ORCHARD_LOCAL=str(LOCAL)))}
    check("THE LANDING'S SUITES STAND IN THE BACKGROUND, READ BACK FROM A REAL PROCESS (landing_env, the environment of the gate, its suite, the nightly and the warm)",
          stood_ == {"the nightly suite": env.BACKGROUND, "a gate's suite": env.BACKGROUND}, stood_)
    (B / "f.txt").write_text("three\n"); g(B, "commit", "-q", "-am", "three"); g(B, "push", "-q")
    sha_three = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_three), sha_three)
    code.gate_cmds = red
    landed = code.tick()
    check("red gate: the live checkout did not move", (not landed) and code.head == sha_two and code.origin == sha_three)
    check("the red verdict carries the rig's output", (not code.gate[sha_three]["ok"]) and any("boom" in ln for ln in code.gate[sha_three]["tail"]), code.gate[sha_three]["tail"])
    code.gate_cmds = green
    landed = code.tick()
    check("a commit is gated once: the red verdict holds for that commit", (not landed) and code.head == sha_two and code.gate[sha_three]["ok"] is False)
    code_b = Code(A, slog, "upstream", gate_cmds=green)          # the supervisor restarted: a fresh Code, nothing remembered
    check("a restarted supervisor keeps each commit's verdict: the red commit is not gated again (its verdict read from the folder)", (not code_b.tick()) and code_b.gate.get(sha_three, {}).get("ok") is False and code_b.gate[sha_three]["at"] == code.gate[sha_three]["at"], code_b.gate.get(sha_three))
    (B / "f.txt").write_text("four\n"); g(B, "commit", "-q", "-am", "four"); g(B, "push", "-q")
    sha_four = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_four), sha_four)
    landed = code.tick()
    check("the next commit is gated afresh and lands", landed and code.head == sha_four and (A / "f.txt").read_text() == "four\n")
    (A / "f.txt").write_text("dirty\n")                                  # a tracked file modified on the live machine
    (B / "f.txt").write_text("five\n"); g(B, "commit", "-q", "-am", "five"); g(B, "push", "-q")
    opened_by(accept_line("claude-fable-x", rev(B)), rev(B))
    landed = code.tick()
    check("a pull that cannot fast-forward is left alone and said", (not landed) and code.head == sha_four and code.pull and code.pull["ok"] is False and code.pull["text"], code.pull)
    g(A, "checkout", "--", "f.txt")
    landed = code.tick()
    check("once the tree is clean the same commit lands (its gate verdict kept)", landed and (A / "f.txt").read_text() == "five\n")
    check("the supervisor's log records the pulls", any("pull" in ln for ln in tail(slog.path, 50)))

    # (a2) THE CANDIDATE (2026-10-05): work pushed to origin/candidate is gated once, promoted to main and landed; red, nothing moves
    gate_runs = lambda sha: sum(1 for ln in tail(Log("gate").path, 400) if ln.endswith("gate for %s" % sha[:7]))
    g(B, "pull", "-q")
    (B / "f.txt").write_text("six\n"); g(B, "commit", "-q", "-am", "six"); g(B, "push", "-q", "origin", "HEAD:candidate")   # to the candidate, not to main
    sha_six = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_six), sha_six)
    main_before = g(origin, "rev-parse", "main").stdout.strip()
    landed = code.tick()
    main_after = g(origin, "rev-parse", "main").stdout.strip()
    check("a green candidate is promoted: origin/main moves to it and the live checkout lands on it, on ONE gate run",
          landed and main_before != sha_six and main_after == sha_six and code.head == sha_six and (A / "f.txt").read_text() == "six\n"
          and code.promote and code.promote["ok"] and gate_runs(sha_six) == 1, (landed, main_after[:7], (code.head or "")[:7], code.promote, gate_runs(sha_six)))
    check("once promoted the candidate is nothing to promote", not code.candidate_ahead and not code.tick())
    code.gate_cmds = red
    (B / "f.txt").write_text("seven\n"); g(B, "commit", "-q", "-am", "seven"); g(B, "push", "-q", "origin", "HEAD:candidate")
    sha_seven = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_seven), sha_seven)
    landed = code.tick()
    sv_ = Supervisor(live=A, children=[], code=code, notifier=Notifier(slog, send=lambda subj, body: None, popup=lambda t, b: None))
    ev_ = sv_.active_events()
    check("a red candidate moves nothing: main and the live checkout stay, the alert names the commit",
          (not landed) and g(origin, "rev-parse", "main").stdout.strip() == sha_six and code.head == sha_six and code.candidate_ahead
          and ("gate red " + sha_seven[:7]) in ev_ and "push again (to candidate)" in ev_["gate red " + sha_seven[:7]], (landed, list(ev_)))
    code.gate_cmds = green
    (B / "f.txt").write_text("eight\n"); g(B, "commit", "-q", "-am", "eight"); g(B, "push", "-q", "origin", "HEAD:candidate")
    sha_eight = g(B, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_eight), sha_eight)
    landed = code.tick()
    check("the next candidate is gated in the red one's place and, green, lands with it (its parent included)",
          landed and code.head == sha_eight and g(origin, "rev-parse", "main").stdout.strip() == sha_eight and ("gate red " + sha_seven[:7]) not in sv_.active_events())
    C = tmp / "third"
    g(tmp, "clone", "-q", str(origin), str(C))
    (C / "g.txt").write_text("direct\n"); g(C, "add", "."); g(C, "commit", "-q", "-m", "direct"); g(C, "push", "-q", "origin", "HEAD:main")   # main moved by a direct push
    sha_direct = g(C, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", sha_direct), sha_direct)
    g(B, "reset", "-q", "--hard", sha_eight)
    (B / "f.txt").write_text("nine\n"); g(B, "commit", "-q", "-am", "nine"); g(B, "push", "-q", "-f", "origin", "HEAD:candidate")   # a candidate built on the old main
    sha_nine = g(B, "rev-parse", "HEAD").stdout.strip()
    landed = code.tick()
    ev_ = sv_.active_events()
    check("a direct push to main still lands as before, and a candidate not built on main is said and never forced",
          landed and code.head == sha_direct and g(origin, "rev-parse", "main").stdout.strip() == sha_direct and code.promote["why"] == "diverged"
          and code.promote["sha"] == sha_nine and "promotion failing" in ev_, (landed, (code.head or "")[:7], code.promote, list(ev_)))

    # (a3) THE MERGE QUEUE (2026-11-06): work pushed to queue/<name> on any base is rebuilt on main and becomes the candidate, the oldest first; one that does not apply waits with an alert
    (C / ".gitattributes").write_text("log.md merge=union\n"); (C / "log.md").write_text("one\n"); g(C, "add", "."); g(C, "commit", "-q", "-m", "a log"); g(C, "push", "-q", "origin", "HEAD:main")
    opened_by(accept_line("claude-fable-x", rev(C)), rev(C))
    code.tick()
    base = g(origin, "rev-parse", "main").stdout.strip()
    D = tmp / "fourth"
    g(tmp, "clone", "-q", str(origin), str(D))
    g(D, "checkout", "-q", "-b", "q1", base)
    (D / "log.md").write_text("one\nfrom q1\n"); (D / "q1.txt").write_text("q1\n"); g(D, "add", "."); g(D, "commit", "-q", "-m", "q1"); g(D, "push", "-q", "origin", "HEAD:queue/q1")
    q1 = g(D, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", q1), q1)
    (C / "log.md").write_text("one\nfrom main\n"); g(C, "commit", "-q", "-am", "main moves"); g(C, "push", "-q", "origin", "HEAD:main")   # main moves past the queued work's base
    opened_by(accept_line("claude-fable-x", rev(C)), rev(C))
    code.tick()
    landed = code.tick()
    main_q = g(origin, "rev-parse", "main").stdout.strip()
    heads = g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout.split()
    g(C, "pull", "-q")
    check("THE MERGE QUEUE: work pushed on an old base is rebuilt on main, gated and landed, its queue branch gone, and two sessions' appends to the design log both stand",
          (A / "q1.txt").exists() and code.head == main_q and not heads and (C / "log.md").read_text().splitlines() == ["one", "from main", "from q1"], (heads, (C / "log.md").read_text()))
    (C / "f.txt").write_text("main's own\n"); g(C, "commit", "-q", "-am", "main writes f"); g(C, "push", "-q", "origin", "HEAD:main")
    opened_by(accept_line("claude-fable-x", rev(C)), rev(C))
    code.tick()
    g(D, "checkout", "-q", "-b", "q2", base)
    (D / "f.txt").write_text("a clash\n"); g(D, "commit", "-q", "-am", "q2 clashes"); g(D, "push", "-q", "origin", "HEAD:queue/q2")
    q2 = g(D, "rev-parse", "HEAD").stdout.strip()
    opened_by(accept_line("claude-fable-x", q2), q2)
    head_was = code.head
    code.tick()
    ev_ = sv_.active_events()
    check("...and work that does not apply on main is left, the live code unmoved, with an alert naming its file and what to do",
          code.head == head_was and "queue queue/q2 does not apply" in ev_ and "f.txt" in ev_["queue queue/q2 does not apply"] and "Rebase that work" in ev_["queue queue/q2 does not apply"], list(ev_))
    check("...a push a Fable model's accept opened is said so in the queue's own line", "accepted by claude-fable-x at" in slog.path.read_text(encoding="utf-8").split("queue queue/q1 (")[-1].splitlines()[0],
          slog.path.read_text(encoding="utf-8")[-600:])
    g(origin, "update-ref", "-d", "refs/heads/queue/q2")

    # (a3b) THE DOOR (ROLES BY MODEL, part 2): nothing lands without a Fable model's review of that exact commit, or the owner's word for it
    g(D, "fetch", "-q", "origin")
    g(D, "checkout", "-q", "-b", "q3", "origin/main")
    (D / "q3.txt").write_text("q3\n"); g(D, "add", "q3.txt"); g(D, "commit", "-q", "-m", "q3"); g(D, "push", "-q", "origin", "HEAD:queue/q3")
    q3 = g(D, "rev-parse", "HEAD").stdout.strip()
    head_was = code.head
    code.tick()
    ev_ = sv_.active_events()
    held = ev_.get("held " + q3[:7]) or ""
    check("THE DOOR: a push no line opens is held - the live code unmoved, its queue branch kept - and said by the alerts' road with the line that opens it",
          code.head == head_was and "has no review" in held and "a review or the owner's `land %s` opens it" % q3[:7] in held and "no record points at it" in held
          and "refs/heads/queue/q3" in g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout, (held, list(ev_)))
    since = review.commit_time(q3, A)

    def read(obj, sha=q3, path=None):
        return code._read_review({"sha": sha, "transcript": str(path or door_tr), "offset": said_line(obj, path)}, sha, since)
    seen = {
        "a Fable model's accept": read(accept_line("claude-fable-x", q3)),
        "the owner's typing": read(owner_line("land %s" % q3[:7])),
        "a sentence holding the words": read(owner_line("do not land %s" % q3[:7])),
        "the owner's prompt sent while a turn ran": read({"type": "attachment", "timestamp": now_z(), "attachment": {"type": "queued_command", "origin": {"kind": "human"},
                                                          "humanTurn": True, "prompt": "land %s" % q3[:7]}}),
        "an Opus model's accept": read(accept_line("claude-opus-x", q3)),
        "a peer's line": read(owner_line("land %s" % q3[:7], origin={"kind": "peer"}, clientPlatform=None)),
        "a task notice": read(owner_line("land %s" % q3[:7], origin={"kind": "task-notification"}, clientPlatform=None)),
        "a queued line of a peer": read({"type": "attachment", "timestamp": now_z(), "attachment": {"type": "queued_command", "origin": {"kind": "peer"}, "prompt": "land %s" % q3[:7]}}),
        "a session's brief": read(owner_line("land %s" % q3[:7], origin=None, turnPosition={"promptIndex": 0})),
        "an older brief marked human with no platform": read(owner_line("land %s" % q3[:7], clientPlatform=None, turnPosition={"promptIndex": 1})),
        "a scheduled prompt": read(owner_line("land %s" % q3[:7], origin=None, turnOrigin="scheduled", promptSource="system")),
        "a model's words": read({"type": "assistant", "timestamp": now_z(), "message": {"id": "m_t", "model": "claude-fable-x", "content": [{"type": "text", "text": "land %s" % q3[:7]}]}}),
        "a tool's result": read({"type": "user", "timestamp": now_z(), "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c", "content": "land %s" % q3[:7]}]}}),
        "the reminder's words in the owner's line": read(owner_line([{"type": "text", "text": "<system-reminder>land %s</system-reminder>" % q3[:7]}, {"type": "text", "text": "ok"}])),
        "land naming another commit": read(owner_line("land %s" % q1[:7])),
        "a line older than the commit": read(owner_line("land %s" % q3[:7], shift=-3600)),
        "a subagent's line": read(accept_line("claude-fable-x", q3), path=code.transcripts / "s1" / "subagents" / "agent-x.jsonl"),
    }
    seen["a record whose line is not there"] = code._read_review({"sha": q3, "transcript": str(door_tr), "offset": 10 ** 9}, q3, since)
    one_was = review._one_commit
    review._one_commit = lambda prefix, repo: (_ for _ in ()).throw(review.Refused("%s names more than one commit: write more of its sha" % prefix))
    try:
        seen["a sha naming two commits"] = read(owner_line("land %s" % q3[:7]))
    finally:
        review._one_commit = one_was
    want = {"a Fable model's accept": "accepted by claude-fable-x at", "the owner's typing": "on the owner's word, said at",
            "the owner's prompt sent while a turn ran": "on sent while a turn ran", "an Opus model's accept": "written by claude-opus-x, not a Fable model",
            "a peer's line": "neither a model's nor the owner's own typing", "a task notice": "neither a model's nor the owner's own typing",
            "a queued line of a peer": "neither a model's nor the owner's own typing", "a session's brief": "neither a model's nor the owner's own typing",
            "an older brief marked human with no platform": "neither a model's nor the owner's own typing", "a scheduled prompt": "neither a model's nor the owner's own typing",
            "a model's words": "names no accept and no land", "a tool's result": "neither a model's nor the owner's own typing",
            "the reminder's words in the owner's line": "names no accept and no land", "land naming another commit": "names no accept and no land",
            "a sentence holding the words": "names no accept and no land",
            "a line older than the commit": "older than the commit", "a subagent's line": "not in a transcript of this project's own folder",
            "a record whose line is not there": "cannot be read", "a sha naming two commits": "more than one commit"}
    opens = ("a Fable model's accept", "the owner's typing", "the owner's prompt sent while a turn ran")
    check("...THE ONE SENTENCE: a commit is taken when a line names its sha and that line is a Fable model's accept or the owner's land - the owner's typing or prompt sent "
          "while a turn ran, the whole prompt land <sha>; every other line refused in its own words (another model's accept, a peer, a task notice, a queued peer, a brief old "
          "or new, a scheduled prompt, a model's words, a tool's result, the app's reminder in the owner's line, a sentence holding the words, another commit, a line older than "
          "the commit, a subagent's file, a line not there, a sha naming two commits)",
          all((seen[k][0] if k in opens else seen[k][1]) and want[k] in (seen[k][0] if k in opens else seen[k][1]) for k in want)
          and all(seen[k][0] is None for k in want if k not in opens), {k: v for k, v in seen.items()})
    seam_at = said_line(accept_line("claude-fable-x", q3, cid="seam1"))
    seam_model = transcript_line.model_of(door_tr, "seam1", 1.0, time.time())[0]
    seam_door = code._read_review({"sha": q3, "transcript": str(door_tr), "offset": seam_at}, q3, since)[0] or ""
    check("...THE SEAM: the hook's model_of and the door read the same line as the same model - by one definition, transcript_line's said_by, the hook's by import", seam_model == "claude-fable-x" and ("by %s at" % seam_model) in seam_door,
          (seam_model, seam_door))
    opened_by(owner_line("land %s" % q3[:7]), q3)
    code.tick()
    q_line = [x for x in slog.path.read_text(encoding="utf-8").splitlines() if "queue queue/q3 (%s) -> candidate" % q3[:7] in x]
    ev_ = sv_.active_events()
    check("...the owner's word opens it: the queue takes the push, and its line says the commit goes on the owner's word, said at that moment on that platform; the held alert gone",
          q_line and "on the owner's word, said at" in q_line[-1] and "on desktop_app" in q_line[-1] and ("held " + q3[:7]) not in ev_, (q_line[-1:], list(ev_)))

    # (a3c) THE DOOR ON EVERY ROAD: asked at the queue, the promotion and the landing; a restart between a build and its promotion strands nothing
    gate_log = lambda: tail(Log("gate").path, 2000)
    runs_of = lambda sha: sum(1 for ln in gate_log() if ln.endswith("gate for %s" % sha[:7]))
    g(B, "fetch", "-q", "origin"); g(B, "checkout", "-q", "-B", "work", "origin/main")
    (B / "c.txt").write_text("straight to the candidate\n"); g(B, "add", "c.txt"); g(B, "commit", "-q", "-m", "c1"); g(B, "push", "-q", "-f", "origin", "HEAD:candidate")
    c1, head_was = rev(B), code.head
    code.tick()
    ev_ = sv_.active_events()
    check("THE DOOR ON THE CANDIDATE'S ROAD: a commit pushed straight to origin/candidate with no record - no gate run on it, not promoted, the live code unmoved, held and said",
          runs_of(c1) == 0 and code.head == head_was and rev(origin, "main") != c1 and "upstream/candidate" in (ev_.get("held " + c1[:7]) or ""), (runs_of(c1), list(ev_)))
    opened_by(accept_line("claude-fable-x", c1), c1)
    landed = code.tick()
    promo = [x for x in tail(slog.path, 400) if "promote %s -> main: ok" % c1[:7] in x]
    check("...its accept of that exact commit opens it: gated once, promoted, landed, the alert gone, the promotion's line saying what opened it",
          landed and code.head == c1 and runs_of(c1) == 1 and ("held " + c1[:7]) not in sv_.active_events() and promo and "accepted by claude-fable-x at" in promo[-1], (landed, promo[-1:]))
    (B / "m.txt").write_text("straight to main\n"); g(B, "add", "m.txt"); g(B, "commit", "-q", "-m", "m1"); g(B, "push", "-q", "origin", "HEAD:main")
    m1 = rev(B)
    g(D, "fetch", "-q", "origin"); g(D, "checkout", "-q", "-B", "q4", "origin/main")
    (D / "q4.txt").write_text("q4\n"); g(D, "add", "q4.txt"); g(D, "commit", "-q", "-m", "q4"); g(D, "push", "-q", "origin", "HEAD:queue/q4")
    q4 = rev(D)
    opened_by(accept_line("claude-fable-x", q4), q4)
    head_was, cand_was = code.head, rev(origin, "candidate")
    code.tick()
    ev_ = sv_.active_events()
    check("THE DOOR ON THE LANDING'S ROAD: a commit pushed straight to origin/main with no record - not landed, no gate run on it, held and said - and nothing is built on it "
          "(a reviewed queue push waits, its branch kept)", code.head == head_was and runs_of(m1) == 0 and "upstream/main" in (ev_.get("held " + m1[:7]) or "")
          and rev(origin, "candidate") == cand_was and "refs/heads/queue/q4" in g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout, (list(ev_), code.head))
    opened_by(owner_line("land %s" % m1[:7]), m1)
    landed = code.tick()
    check("...the owner's land opens it: main landed, the alert gone, and the queue builds on it again",
          landed and g(A, "merge-base", "--is-ancestor", m1, "HEAD").returncode == 0 and ("held " + m1[:7]) not in sv_.active_events()
          and "refs/heads/queue/q4" not in g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout, (landed, code.head, list(sv_.active_events())))
    g(D, "fetch", "-q", "origin"); g(D, "checkout", "-q", "-B", "q5", base)    # on an old main: its build is a new commit, opened only through the kept build
    (D / "q5.txt").write_text("q5\n"); g(D, "add", "q5.txt"); g(D, "commit", "-q", "-m", "q5"); g(D, "push", "-q", "origin", "HEAD:queue/q5")
    q5 = rev(D)
    opened_by(owner_line("land %s" % q5[:7]), q5)
    code.fetch()
    code._from_queue()                                    # the build, and nothing after it: the supervisor stops here
    built = rev(origin, "candidate")
    code_r = Code(A, slog, "upstream", gate_cmds=green)               # a new supervisor on the same state, between the build and its promotion
    landed = code_r.tick()
    promo = [x for x in tail(slog.path, 400) if "promote %s -> main: ok" % built[:7] in x]
    check("A NEW SUPERVISOR BETWEEN A BUILD AND ITS PROMOTION: the candidate goes on - gated, promoted, landed - its line saying what opened it, the kept build followed to its tip's line",
          built != q5 and landed and code_r.head == built and promo and "built from %s, on the owner's word" % q5[:7] in promo[-1], (built[:7], landed, promo[-1:]))
    code = code_r
    sv_.code = code
    g(D, "fetch", "-q", "origin"); g(D, "checkout", "-q", "-B", "q6", "origin/main")
    (D / "q6.txt").write_text("q6\n"); g(D, "add", "q6.txt"); g(D, "commit", "-q", "-m", "q6"); g(D, "push", "-q", "origin", "HEAD:queue/q6")
    q6 = rev(D)
    g(D, "checkout", "-q", "-B", "q7", base)
    (D / "f.txt").write_text("another clash\n"); g(D, "commit", "-q", "-am", "q7 clashes"); g(D, "push", "-q", "origin", "HEAD:queue/q7")
    opened_by(accept_line("claude-fable-x", rev(D)), rev(D))
    code.tick()
    ev_ = sv_.active_events()
    were = ("held " + q6[:7]) in ev_ and "queue queue/q7 does not apply" in ev_
    g(origin, "update-ref", "-d", "refs/heads/queue/q6"); g(origin, "update-ref", "-d", "refs/heads/queue/q7")
    code.tick()
    ev_ = sv_.active_events()
    check("A BRANCH DELETED TAKES ITS ALERT WITH IT: a held push and one that does not apply, each deleted from origin - both alerts gone at the next look",
          were and ("held " + q6[:7]) not in ev_ and "queue queue/q7 does not apply" not in ev_, (were, list(ev_)))
    import contextlib as _cl
    import io as _io
    sv_h = Supervisor(live=A, children=[], code=code, notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: None), port=0)
    door_url = "http://127.0.0.1:%d/review" % sv_h.serve_http()
    g(D, "fetch", "-q", "origin"); g(D, "checkout", "-q", "-B", "q8", "origin/main")
    (D / "q8.txt").write_text("q8\n"); g(D, "add", "q8.txt"); g(D, "commit", "-q", "-m", "q8"); g(D, "push", "-q", "origin", "HEAD:queue/q8")
    q8 = rev(D)
    code.fetch()

    def accept_via(path, written, model="claude-fable-x", shift=0.0):
        """app/review.py's accept, for real, against the running supervisor's /review: (what it printed, why it was refused, records before, records after)."""
        said_line(accept_line(model, q8, cid="r" + str(len(code.review_records())), written=written, shift=shift), path)
        n0, out = len(code.review_records()), _io.StringIO()
        with _cl.redirect_stdout(out):
            try:
                review.accept(written, path, door_url)
                no = ""
            except review.Refused as ex:
                no = str(ex)
        return out.getvalue(), no, n0, len(code.review_records())
    folder = transcripts_of(A)
    seen = {"opens": accept_via(folder / "r1.jsonl", q8[:9]),
            "another folder": accept_via(folder / "r2" / "subagents" / "agent-r.jsonl", q8[:9]),
            "older than the commit": accept_via(folder / "r3.jsonl", q8[:9], shift=-3600),
            "a commit it cannot read": accept_via(folder / "r4.jsonl", "abcdef0123"),
            "another model": accept_via(folder / "r5.jsonl", q8[:9], model="claude-opus-x")}
    sv_h.http.shutdown()
    want = {"another folder": "not in a transcript of this project's own folder", "older than the commit": "older than the commit",
            "a commit it cannot read": "cannot read the commit it names", "another model": "not a Fable model"}
    kept = [r for r in code.review_records() if r.get("sha") == q8]
    check("THE ACCEPT'S ANSWER IS THE DOOR'S OWN READING: review.py hands its pointer to the running supervisor, which reads the line as the door does and keeps it only when it opens "
          "- the door's words printed for an opening line, one pointer kept; each refusal (another folder, a line older than the commit, a commit it cannot read, another model) "
          "printed and nothing kept", ("the door opens for %s: accepted by claude-fable-x" % q8) in seen["opens"][0] and not seen["opens"][1] and seen["opens"][3] == seen["opens"][2] + 1
          and len(kept) == 1 and kept[0]["kind"] == "accept" and all(want[k] in seen[k][1] and "nothing is kept" in seen[k][1] and seen[k][3] == seen[k][2] for k in want),
          {k: (v[1][:160], v[2], v[3]) for k, v in seen.items()})
    landed = code.tick()
    check("...and the pointer it kept opens the door: the push is built, gated and landed", landed and g(A, "merge-base", "--is-ancestor", q8, "HEAD").returncode == 0, (landed, code.head))
    g(D, "fetch", "-q", "origin"); g(D, "checkout", "-q", "-B", "q9", base)
    (D / "q9.txt").write_text("q9\n"); g(D, "add", "q9.txt"); g(D, "commit", "-q", "-m", "q9"); g(D, "push", "-q", "origin", "HEAD:queue/q9")
    q9 = rev(D)
    opened_by(accept_line("claude-fable-x", q9), q9)
    code.fetch()
    git_was = code.git

    def ends_after_push(*a, **k):
        got = git_was(*a, **k)
        if a[:1] == ("push",) and any("refs/heads/candidate" in str(x) for x in a):
            raise RuntimeError("the supervisor ended here, right after the push")
        return got
    code.git = ends_after_push
    try:
        code._from_queue()
        ended = False
    except RuntimeError:
        ended = True
    code.git = git_was
    built9 = rev(origin, "candidate")
    code_e = Code(A, slog, "upstream", gate_cmds=green)               # the next supervisor, on the same state
    landed = code_e.tick()
    promo = [x for x in tail(slog.path, 400) if "promote %s -> main: ok" % built9[:7] in x]
    check("THE BUILD POINTER IS KEPT BEFORE THE PUSH: a supervisor ended right after the push - its queue branch gone, nothing written after it - and the next one on the "
          "same state promotes and lands the candidate, the kept build followed to its tip's accept", ended and built9 != q9 and landed and code_e.head == built9
          and "refs/heads/queue/q9" not in g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout and promo and "built from %s, accepted by" % q9[:7] in promo[-1],
          (ended, built9[:7], landed, promo[-1:]))
    code = code_e
    sv_.code = code
    g(D, "checkout", "-q", "-B", "side", "origin/main")
    (D / "side.txt").write_text("side\n"); g(D, "add", "side.txt"); g(D, "commit", "-q", "-m", "side"); g(D, "push", "-q", "origin", "HEAD:side")   # a commit the live repository can read, on no road
    q10 = rev(D)
    code.fetch()
    at10 = said_line(accept_line("claude-fable-x", q10, written=q10[:9]), folder / "r6.jsonl")
    r6 = folder / "r6.jsonl"
    handed = {"written": q10[:9], "transcript": str(r6), "offset": at10}
    first = code.take_review(handed)
    again = [code.take_review(dict(handed, transcript=t_)) for t_ in (str(r6).lower(), str(r6).replace("\\", "/"), str(r6.parent / ".." / r6.parent.name / r6.name))]
    again.append(code.take_review(dict(handed, offset=str(at10))))
    peer_at = said_line(owner_line("python app/review.py accept %s" % q10[:9], origin={"kind": "peer"}, clientPlatform=None), r6)
    built = code.take_review({"kind": "built", "of": q10, "written": q10[:9], "transcript": str(r6), "offset": peer_at})
    mine = [r for r in code.review_records() if r.get("sha") == q10]
    check("THE POINTER KEPT IS WHAT THE DOOR READ: one line handed under other spellings of its path (its case, its slashes, a .. segment) and of its offset keeps one "
          "record - its path the one the door resolved, its offset the integer it seeks to, its kind the line's own (an accept); a line that is no accept and no land keeps "
          "nothing, whatever else is handed", first.get("opened") and all(a.get("opened") for a in again) and not built.get("opened") and len(mine) == 1
          and mine[0]["kind"] == "accept" and mine[0]["transcript"] == code.line_of({"transcript": str(r6), "offset": 0})[0] and mine[0]["offset"] == at10, (first, again, built, mine))
    every = {}
    for nm in ("tip-a", "tip-b", "both"):                 # two tips and one candidate built from both: commits the live repository can read, on no road
        g(D, "checkout", "-q", "-B", nm, "origin/main")
        (D / (nm + ".txt")).write_text(nm + "\n"); g(D, "add", nm + ".txt"); g(D, "commit", "-q", "-m", nm); g(D, "push", "-q", "origin", "HEAD:" + nm)
        every[nm] = rev(D)
    code.fetch()
    opened_by(accept_line("claude-fable-x", every["tip-a"]), every["tip-a"])
    for nm in ("tip-a", "tip-b"):
        code.keep_record({"kind": "built", "sha": every["both"], "of": every[nm]})
    shut, shut_why = code.door(every["both"])
    opened_by(accept_line("claude-fable-x", every["tip-b"]), every["tip-b"])
    open_, _no = code.door(every["both"])
    check("ONE CANDIDATE OF SEVERAL TIPS OPENS ONLY WHEN EVERY TIP OPENS: one tip accepted, the other not - the door stays shut and names the unopened tip; both accepted - it opens and names each",
          shut is None and any("its build's tip %s" % every["tip-b"][:7] in w for w in shut_why)
          and open_ is not None and "built from %s, accepted by" % every["tip-a"][:7] in open_ and "built from %s, accepted by" % every["tip-b"][:7] in open_, (shut, shut_why, open_))

    # (a3c) THE QUEUE TAKES EVERYTHING ACCEPTED AS ONE CANDIDATE: one gate, one landing, each tip's record kept and named; a tip that clashes with one before it is left out and said
    def queued_tip(name, file_, text, on):
        g(D, "fetch", "-q", "origin")
        g(D, "checkout", "-q", "-B", name, on)
        (D / file_).write_text(text); g(D, "add", file_); g(D, "commit", "-q", "-m", name); g(D, "push", "-q", "origin", "HEAD:queue/" + name)
        sha_ = rev(D)
        opened_by(accept_line("claude-fable-x", sha_), sha_)
        time.sleep(1.1)                                   # push order is the commits' own moments, a second apart
        return sha_
    code.fetch()
    main_b = rev(origin, "main")
    b1, b2, b3 = queued_tip("b1", "b1.txt", "b1\n", main_b), queued_tip("b2", "b2.txt", "b2\n", main_b), queued_tip("b3", "b1.txt", "b3 clashes with b1\n", main_b)
    code.gate_cmds = green
    code.fetch()
    gates_was = set(code.gate)
    landed = code.tick()
    cand_b = rev(origin, "candidate")
    log_b = tail(slog.path, 400)
    promo = [x for x in log_b if "promote %s -> main: ok" % cand_b[:7] in x]
    heads_b = g(origin, "for-each-ref", "--format=%(refname)", "refs/heads/queue").stdout.split()
    check("THE QUEUE TAKES EVERYTHING ACCEPTED AS ONE CANDIDATE: two accepted tips rebuilt on main into one candidate holding both, one gate, one landing whose line names both tips' accepts, their branches gone",
          landed and code.head == cand_b and (A / "b1.txt").read_text() == "b1\n" and (A / "b2.txt").exists() and set(code.gate) - gates_was == {cand_b}
          and promo and "built from %s, accepted by" % b1[:7] in promo[-1] and "built from %s, accepted by" % b2[:7] in promo[-1]
          and "refs/heads/queue/b1" not in heads_b and "refs/heads/queue/b2" not in heads_b, (landed, cand_b[:7], sorted(set(code.gate) - gates_was), promo[-1:], heads_b))
    check("...a tip that does not apply on the ones before it is left out of the candidate and said, its branch kept for the next look",
          "refs/heads/queue/b3" in heads_b and any("queue queue/b3 (%s) left out of this candidate: it does not apply on queue/b1" % b3[:7] in x and "b1.txt" in x for x in log_b), log_b[-6:])
    g(origin, "update-ref", "-d", "refs/heads/queue/b3")
    main_c = rev(origin, "main")
    c1, c2 = queued_tip("c1", "c1.txt", "c1\n", main_c), queued_tip("c2", "c2.txt", "c2\n", main_c)
    code.gate_cmds = [[py, "-c", "import os, sys; sys.exit(1 if os.path.exists('c2.txt') else 0)"]]   # red wherever c2's work stands
    code.fetch()
    gates_was = set(code.gate)
    code.tick()
    batch_c = rev(origin, "candidate")
    red_batch = code.gate.get(batch_c, {}).get("ok") is False and code.head == main_c
    code.tick()
    alone_1 = rev(origin, "candidate")
    code.tick()
    alone_2 = rev(origin, "candidate")
    log_c = tail(slog.path, 400)
    check("...A RED BATCH IS TRIED AGAIN TIP BY TIP: the candidate of both red at its gate, its tips built again one at a time in push order - the first lands, the red one is found and stays out",
          red_batch and (A / "c1.txt").exists() and not (A / "c2.txt").exists() and code.gate.get(alone_1, {}).get("ok") is True and code.gate.get(alone_2, {}).get("ok") is False
          and len({batch_c, alone_1, alone_2}) == 3 and any("its tips are built again one at a time" in x for x in log_c) and code.batch["alone"] == [],
          (red_batch, batch_c[:7], alone_1[:7], alone_2[:7], {k[:7]: v.get("ok") for k, v in code.gate.items() if k not in gates_was}, code.batch))
    code.gate_cmds = green

    # (a2) A CHILD THE NEXT CODE DOES NOT NAME DOES NOT OUTLIVE THE HANDOVER (2026-12-22, the dev and standing proving servers retired): a
    # supervisor leaving for the keeper (exit 3) stops every child it started but the server the next one adopts (Versions.first: releases.json),
    # so a child the new code no longer names is stopped by the supervisor that started it - real stand-ins, each holding a port
    listen = "import socket, time; s = socket.socket(); s.bind(('127.0.0.1', %d)); s.listen(); time.sleep(120)"
    p_srv, p_old = a_port(), a_port()
    srv_k = Child("server", [py, "-c", listen % p_srv], cwd=tmp)
    old_k = Child("dev", [py, "-c", listen % p_old], cwd=tmp)       # a child the code before named and the next code does not
    srv_k.start()
    old_k.start()
    t0 = time.time()
    while time.time() - t0 < 20 and not (port_answers(p_srv) and port_answers(p_old)):
        time.sleep(0.1)
    up_ = port_answers(p_srv) and port_answers(p_old)
    leaving = Supervisor(live=tmp, children=[srv_k, old_k], code=code, notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: True), port=0)
    leaving.shutdown(keep_server=True)                    # the exit for the keeper, as run() ends it at RELOAD_EXIT
    t0 = time.time()
    while time.time() - t0 < 15 and port_answers(p_old):
        time.sleep(0.1)
    kept_srv, gone_old = srv_k.alive() and port_answers(p_srv), (not old_k.alive()) and not port_answers(p_old)
    srv_k.stop()
    check("A CHILD THE NEXT CODE DOES NOT NAME DOES NOT OUTLIVE THE HANDOVER: a supervisor leaving for the keeper stops every child it started but the server "
          "the next one adopts - the stand-in no longer named has ended and its port answers nobody; the server still answers",
          up_ and kept_srv and gone_old, (up_, kept_srv, gone_old, srv_k.status(), old_k.status()))

    # (b) children: the restart discipline
    CRASH_WAIT, STORM_WINDOW = 0.05, 60.0
    c1 = Child("c1", [py, "-c", "import sys,time; print('hi', flush=True); time.sleep(0.2); sys.exit(3)"], cwd=tmp)
    t0 = time.time()
    while time.time() - t0 < 3.0 and c1.restarts < 2:
        c1.tick(slog); time.sleep(0.05)
    check("a child that exits 3 (code changed) is respawned at once", c1.restarts >= 2 and c1.last["kind"] == "code changed", c1.status())
    cw = Child("cw", [py, "-c", "import os; os._exit(%d)" % ENDED_BY_WINDOWS], cwd=tmp)
    t0 = time.time()
    while time.time() - t0 < 3.0 and cw.restarts < 1:
        cw.tick(slog); time.sleep(0.05)
    cw.stop()
    check("A CHILD ENDED BY WINDOWS SHUTTING DOWN (exit code 0x40010004, the restart of 2026-11-06) is said so - no crash, none counted toward a storm",
          cw.last is not None and cw.last["code"] == ENDED_BY_WINDOWS and cw.last["kind"] == "ended by Windows shutting down" and cw.exits == [], cw.status())
    check("the child's output landed in its rolling log", any("hi" in ln for ln in tail(c1.log.path, 20)), tail(c1.log.path, 5))
    c1.stop()
    c2 = Child("c2", [py, "-c", "import sys; sys.exit(1)"], cwd=tmp)
    t0 = time.time()
    while time.time() - t0 < 6.0 and c2.paused_until == 0.0:
        c2.tick(slog); time.sleep(0.05)
    check("four crashes in a minute pause the child (a crash storm)", c2.paused_until > time.time() and c2.last["kind"] == "crash storm" and c2.restarts == 4, c2.status())
    c2b = Child("c2", [py, "-c", "import sys; sys.exit(1)"], cwd=tmp)   # the supervisor restarted: the same child, nothing remembered
    c2b.tick(slog)
    check("a restarted supervisor keeps the child's crashes and its pause: still paused, not started", c2b.paused_until == c2.paused_until and len(c2b.exits) == 4 and not c2b.alive(), (c2b.paused_until, c2.paused_until, c2b.exits))
    st = c2.status()
    check("the status says paused, not running", st["alive"] is False and st["paused_s"] > 0)
    paused = c2.p
    c2.resume()
    c2.tick(slog)
    check("a landed pull ends the pause early: it is started again", paused is None and c2.paused_until == 0.0 and c2.p is not None, c2.status())
    c2.stop()
    held = {"why": "held by a stranger"}
    c3 = Child("c3", [py, "-c", "import time; time.sleep(5)"], cwd=tmp, blocked=lambda: held["why"])
    c3.tick(slog)
    check("a blocked child waits and says why", (not c3.alive()) and c3.block_reason == "held by a stranger")
    held["why"] = None
    c3.tick(slog)
    check("and starts once the block clears", c3.alive() and c3.block_reason is None)
    c3.stop()
    answers = {"ok": False}
    c4 = Child("c4", [py, "-c", "import time; time.sleep(30)"], cwd=tmp, probe=lambda: answers["ok"], probe_every=0.0, probe_misses=3)
    c4.tick(slog); time.sleep(0.3)
    for _ in range(2):
        c4.tick(slog); time.sleep(0.05)
    check("a child alive but not answering its probe is not restarted on one or two misses", c4.alive() and c4.misses == 2 and c4.restarts == 0, c4.status())
    c4.tick(slog)
    t0 = time.time()
    while time.time() - t0 < 3.0 and not (c4.alive() and c4.restarts == 1):
        c4.tick(slog); time.sleep(0.05)
    check("at the third miss in a row it is stopped and started again, the exit named 'not answering' and no crash counted", c4.alive() and c4.restarts == 1 and c4.last["kind"] == "not answering" and c4.exits == [] and c4.misses == 0, c4.status())
    answers["ok"] = True
    c4.tick(slog); c4.tick(slog)
    check("an answer resets the count", c4.misses == 0 and c4.alive())
    c4.stop()
    dead = subprocess.Popen([py, "-c", "pass"]); dead_p = procs.of(dead.pid); dead.wait()
    check("running: mine yes, a finished one no", procs.running(procs.me()) and not procs.running(dead_p))
    import rounds as _rn_t
    rj = paths.round_file(LOCAL); rj.parent.mkdir(parents=True, exist_ok=True)
    check("no round marker: the trader is not fresh, the phrase says no round yet", trader_round() is None and not trader_fresh() and trader_phrase(None) == "trader: no round yet")
    rj.write_text(json.dumps({"at": "x", "epoch": time.time() - 30, "pid": 5, "code": "abc", "phase": "fills", "t": "2026-09-28", "books": {"alpha": 0, "alpha:sync": "synced", "beta": 0}}), encoding="utf-8")
    d_ = trader_round()
    check("a marker 30 s old: fresh, not stale, its phrase names the phase, the date, the pid and the books' words (a sync deed shown, a quiet fill count too)", trader_fresh() and not d_["stale"] and 25 <= d_["age_s"] <= 40 and trader_phrase(d_).startswith("trader round fills") and "alpha:sync synced" in trader_phrase(d_) and "pid 5" in trader_phrase(d_), trader_phrase(d_))
    rj.write_text(json.dumps({"at": "x", "epoch": time.time() - _rn_t.ROUND_SECS * _rn_t.SILENT_ROUNDS - 5, "pid": 5, "code": "abc", "phase": "starting", "t": None, "books": {}}), encoding="utf-8")
    check("a marker older than three rounds: stale, the probe misses, the phrase says SILENT", not trader_fresh() and trader_round()["stale"] and trader_phrase(trader_round()).startswith("TRADER SILENT: round starting"), trader_phrase(trader_round()))
    rj.unlink()
    old_pj = LOCAL / "ibkr" / "paper.json"                    # the old connection file, read by nothing: its presence starts no gateway
    old_pj.parent.mkdir(parents=True, exist_ok=True)
    old_pj.write_text('{"gateway": true, "port": 5000}', encoding="utf-8")
    login_was = {n: os.environ.pop(n, None) for n in brokers.PAPER_LOGIN}
    try:
        gw_none = gateway_child(A)
        os.environ["IBKR_PAPER_USERNAME"] = "rig-user-zq53"
        gw_part = gateway_child(A)
    finally:
        old_pj.unlink()
        for n_, v_ in login_was.items():
            os.environ.pop(n_, None)
            if v_ is not None:
                os.environ[n_] = v_
    check("the gateway child is the session owner, probed by its fact: none where the paper login is not given, an old paper.json beside read by nothing; "
          "one where it is given in part, so its login says what is missing", gw_none is None and gw_part is not None and gw_part.argv[-1] == "--own")
    rig_me = procs.me()
    check("a recorded owner whose pid another, younger process holds now (this rig) does not hold ours back, nor does a bare pid",
          foreign_owner(A, {"owner": procs.said(procs.Proc(rig_me.pid, rig_me.born - 10_000_000))}) is None and foreign_owner(A, {"pid": rig_me.pid}) is None)
    fake_owner = subprocess.Popen([py, "-c", "import time; time.sleep(20)", "gateway.py", "--own"])
    try:
        fo = procs.of(fake_owner.pid)                         # the Popen holds its handle
        why = foreign_owner(A, {"owner": procs.said(fo)})
        check("an owner that runs as itself holds ours back, said: what it is (pid@moment, its start, its command line) and what resumes ours",
              why is not None and procs.said(fo) in why and "gateway.py --own" in why and "ours starts when it ends" in why, why)
        held_gw = Child("gw_rig", [py, "-c", "import time; time.sleep(5)"], cwd=tmp, blocked=lambda: foreign_owner(A, {"owner": procs.said(fo)}))
        held_gw.tick(slog)
        check("...the child waits and says why - not started, no exit, no crash counted", (not held_gw.alive()) and held_gw.block_reason == why and held_gw.exits == [] and held_gw.paused_until == 0.0, held_gw.status())
    finally:
        fake_owner.kill(); fake_owner.wait()
    check("...and once it ended, nothing holds ours back", foreign_owner(A, {"owner": procs.said(fo)}) is None)
    if os.name == "nt":
        check("no trader loop running: nothing blocks ours", foreign_trader(A, lambda: []) is None)   # the list handed in: this rig runs in the gate, beside the machine's real trader
        fake = subprocess.Popen([py, "-c", "import time; time.sleep(20)", "trader.py", "--loop"])       # a process whose command line says trader.py --loop
        time.sleep(0.5)
        why = foreign_trader(A)
        check("a trader loop the supervisor did not start (found in the process list) blocks ours", why is not None and str(fake.pid) in (why or ""), why)
        shell = subprocess.Popen([os.environ["COMSPEC"], "/k", "rem trader.py --loop"], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)   # no Python: it names the loop, as a search for it does
        asked_l, named_l = trader_loops(), procs.command(procs.of(shell.pid)) or ""
        shell.kill(); shell.wait()
        check("a process that only names the trader's loop and is no Python (a shell, a search) blocks nothing, the loop beside it still found",
              "trader.py --loop" in named_l and shell.pid not in asked_l and fake.pid in asked_l, (named_l, shell.pid, asked_l))
        fake.kill(); fake.wait()
        check("and once it is gone it no longer blocks", str(fake.pid) not in (foreign_trader(A) or ""), foreign_trader(A))

    told_t = [OSError("the system's process table could not be read"), []]

    def table_t():
        got_t = told_t.pop(0)
        if isinstance(got_t, OSError):
            raise got_t
        return got_t
    c_t = Child("trader_rig", [py, "-c", "import time; time.sleep(20)"], cwd=tmp, blocked=lambda: foreign_trader(A, table_t))
    c_t.tick(slog)
    first_t = (c_t.alive(), c_t.status()["blocked"], list(c_t.exits))
    c_t.tick(slog)
    then_t = c_t.alive()
    c_t.stop()
    check("WHETHER ANOTHER TRADER LOOP RUNS NOT KNOWN, OURS WAITS: the machine's processes unreadable, the trader is not started and says why, nothing raised and no exit counted; asked again at the next tick and answered, it starts",
          first_t == (False, "whether another trader loop runs cannot be told: the system's process table could not be read", []) and then_t, (first_t, then_t))

    # (c) notify: once per event while it lasts
    sent = []
    popped = []
    n = Notifier(slog, send=lambda s, b: sent.append(s), popup=lambda t_, b_: popped.append((t_, b_)) or True)
    halted = Standing({"book x halted": Alert("boom", OWNER, "the book x")})
    n.sync(halted); n.sync(halted)
    check("an alert for the owner is sent once while it lasts - the email and the Windows pop-up, each once", sent == ["Orchard: book x halted"] and popped == [("Orchard: book x halted", "boom")], (sent, popped))
    n.sync(Standing()); n.sync(halted)
    check("an alert that cleared and returned is sent again (and pops again)", len(sent) == 2 and len(popped) == 2, (sent, popped))
    lines_was = len(alerts_file().read_text(encoding="utf-8").splitlines()) if alerts_file().exists() else 0
    n.sync(Standing(dict(halted, **{"gate red abc1234": Alert("suite -> exit 1", SESSIONS, "the kept verdicts")})))
    said_ = [json.loads(x) for x in alerts_file().read_text(encoding="utf-8").splitlines()[lines_was:]]
    check("AN ALERT REACHES WHO ACTS ON IT: a gate red is the sessions' - a line of alerts.jsonl saying so and of supervisor.log, never the pop-up or the email",
          len(sent) == 2 and len(popped) == 2 and [(a["key"], a["to"]) for a in said_] == [("gate red abc1234", SESSIONS)] and any("alert for the sessions: gate red abc1234" in l_ for l_ in tail(slog.path, 20)), (sent, popped, said_))
    try:
        n.sync(Standing({"a bare word": "no one named"}))
        bare = None
    except TypeError as ex:
        bare = str(ex)
    check("...an alert born without who acts on it is refused, and said to no one", bare is not None and "a bare word" in bare and "a bare word" not in alerts_file().read_text(encoding="utf-8"), bare)
    born_bare = []
    for args_ in (("w", SESSIONS, ""), ("w", SESSIONS, None)):
        try:
            Alert(*args_)
        except ValueError as ex:
            born_bare.append(str(ex))
    try:
        n.sync({"book x halted": Alert("boom", OWNER, "the book x")})
        plain = None
    except TypeError as ex:
        plain = str(ex)
    check("...an alert born without the source that bore it is refused at its birth, and the notifier takes only a Standing (the alerts with the sources not read yet)",
          len(born_bare) == 2 and plain is not None and "Standing" in plain, (born_bare, plain))
    poppedB = []
    nB = Notifier(slog, send=lambda s, b: None, popup=lambda t_, b_: poppedB.append(t_) or True)   # the supervisor restarted: a fresh Notifier
    nB.sync(halted)
    nB.sync(Standing()); nB.sync(halted)
    check("a restarted supervisor keeps what it said: an alert still active is not popped again; once it cleared and returned it is", poppedB == ["Orchard: book x halted"], poppedB)
    check("no mail config: no email, the pop-up still goes (it needs no account)", (lambda q: (q.sync(Standing({"book y halted": Alert("r", OWNER, "the book y")})), q.popped)[1])(Notifier(slog, cfg_path=tmp / "none.json", popup=lambda t_, b_: True)) == ["book y halted"])
    _ends_rig(check, tmp, slog)
    check("no config = not configured (recorded, not sent)", Notifier(slog, cfg_path=tmp / "none.json", popup=lambda t_, b_: False).configured() is False)

    # (d) the status server
    sup = Supervisor(live=A, children=[c3], code=code, notifier=n, port=0)
    sup.tick()
    port = sup.serve_http()
    body = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/status.json" % port, timeout=5).read().decode("utf-8"))
    check("/status.json carries code, children, notify, events", body["code"]["head"] == code.head and body["children"][0]["name"] == "c3" and "notify" in body and "events" in body)
    check("status.json on disk equals what is served", json.loads((sup_dir() / "status.json").read_text(encoding="utf-8"))["now"] == body["now"])
    import supervisor_doing as _sd
    code.under_way = {"what": "gate", "sha": "e" * 40, "since": now_s()}
    sup.tick()
    read_on, disk_on = _sd.doing("http://127.0.0.1:%d/status.json" % port), json.loads((sup_dir() / "status.json").read_text(encoding="utf-8"))["code"]["under_way"]
    code.under_way = None
    sup.tick()
    read_off = _sd.doing("http://127.0.0.1:%d/status.json" % port)
    check("WHAT THE SUPERVISOR IS DOING NOW reaches its readers: the served status read by the one reader (library/supervisor_doing.py) says the gate under way, its commit and since when, and the copy on disk the same; once it ends, nothing under way",
          read_on.word == "under way" and read_on.what == "gate" and read_on.sha == "e" * 40 and disk_on == {"what": "gate", "sha": "e" * 40, "since": read_on.since} and read_off.word == "nothing under way", (read_on, disk_on, read_off))
    sup.log.write("the last line")
    txt = urllib.request.urlopen("http://127.0.0.1:%d/log/supervisor?n=1" % port, timeout=5).read().decode("utf-8")
    check("/log/<name>?n=1 is the log's last line", txt.endswith("the last line"), txt)
    sub_q = subscribe(); slog.write("a line for the stream"); got = sub_q.get(timeout=2); unsubscribe(sub_q)
    check("a log line is published the moment it is written, with its log's name", got[0] == "rig" and got[1].endswith("a line for the stream"), got)
    import threading as _th
    seen = {"status": None, "line": None}
    def reader():
        with urllib.request.urlopen("http://127.0.0.1:%d/stream" % port, timeout=10) as r:
            for raw in r:
                ln = raw.decode("utf-8", "replace").rstrip("\r\n")
                if ln.startswith("data: [status]"): seen["status"] = ln
                elif ln.startswith("data: ["):
                    seen["line"] = ln; break
    th = _th.Thread(target=reader, daemon=True); th.start()
    time.sleep(0.8); Log("gate").write("gate rig line for the stream"); th.join(timeout=5)
    check("GET /stream: a status line first, then the gate's lines as they are written", seen["status"] and "children:" in seen["status"] and seen["line"] and "[gate]" in seen["line"] and seen["line"].endswith("gate rig line for the stream"), seen)
    rq = urllib.request.Request("http://127.0.0.1:%d/restart" % port, method="POST")
    ans = json.loads(urllib.request.urlopen(rq, timeout=5).read().decode("utf-8"))
    check("POST /restart marks the supervisor for the keeper: it will exit 3 at the next tick", ans.get("restarting") is True and sup.reload and "restart asked" in sup.reload, sup.reload)
    # A PROCESS IS ON OLD CODE ONLY WHEN A FILE IT LOADED DIFFERS: (1) the judgement with hand sets
    check("the judgement: changed names meeting the loaded names are those; changed names meeting none are none",
          changed_loaded(["app/landing.py", "notes.txt"], {"app/landing.py", "app/supervisor.py"}) == ["app/landing.py"] and changed_loaded(["notes.txt"], {"app/landing.py"}) == []
          and changed_words(["a", "b", "c", "d", "e"]) == "a, b, c and 2 more" and changed_words(["a", "b"]) == "a, b")
    # (2) the derivation on this real process
    lf = loaded_files()
    check("the files this process loaded are derived from sys.modules: supervisor, landing and procs are in, nothing is outside the checkout, no backslash",
          {"app/supervisor.py", "app/landing.py", "library/procs.py"} <= lf and not any("\\" in f_ or f_.startswith("..") or ":" in f_ or f_.startswith("/") for f_ in lf), sorted(lf)[:5])
    # NO REMOTE FOLLOWED (settings UPDATES_FROM not given): the remote holds a newer main, a candidate and a queued branch, and a minute's duty reaches
    # none of them - no git command that speaks to a remote, no gate, no nightly, the checkout where it was; the status says it, and no alert waits for a fetch
    o_nf = tmp / "origin_nf.git"
    g(tmp, "clone", "-q", "--bare", str(origin), str(o_nf))
    nf, w_nf = tmp / "follows_none", tmp / "nf_writer"
    g(tmp, "clone", "-q", str(o_nf), str(nf))
    g(tmp, "clone", "-q", str(o_nf), str(w_nf))
    (w_nf / "nf.txt").write_text("ahead\n"); g(w_nf, "add", "nf.txt"); g(w_nf, "commit", "-q", "-m", "nf")
    for ref_ in ("main", "candidate", "queue/nf"):
        g(w_nf, "push", "-q", "origin", "HEAD:" + ref_)
    import types
    asked_nf, gated_nf, nightly_nf = [], [], []
    code_nf = Code(nf, slog, None, gate_cmds=None)
    git_nf = code_nf.git
    code_nf.git = lambda *a, **k: asked_nf.append(a[0]) or git_nf(*a, **k)
    code_nf.run_gate = lambda *a, **k: gated_nf.append(a) or {"ok": True}
    code_nf.run_nightly = lambda *a, **k: nightly_nf.append(a)
    code_nf.moment = lambda: 1
    head_nf = rev(nf)
    landed_nf = code_nf.tick()
    code_nf.nightly_tick(every=0.0)
    reached_nf = [a_ for a_ in asked_nf if a_ in ("fetch", "push", "pull", "ls-remote", "merge", "remote")]
    sv_nf = Supervisor(live=nf, children=[], code=code_nf, notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: None), port=0)
    ev_nf = sv_nf.active_events()
    st_nf = code_nf.status()
    check("NO REMOTE FOLLOWED: a minute's duty runs no git command that reaches a remote, no gate and no nightly, though the remote holds a newer main, a candidate and a queued branch; the checkout stays at its head",
          not landed_nf and reached_nf == [] and gated_nf == [] and nightly_nf == [] and rev(nf) == head_nf and code_nf.origin is None and code_nf.candidate is None and asked_nf, (asked_nf, gated_nf, nightly_nf))
    check("...its status says it follows no remote, the one line a follower sees says so, and neither the fetch nor the queue is a source waiting to be read: no alert can wait on them",
          st_nf["follows"] is None and "follows no remote" in Supervisor.one_line(types.SimpleNamespace(lock=threading.Lock(), status={"code": st_nf}))
          and not ({"the fetch", "the queue's look"} & set(ev_nf.unread)) and not [k_ for k_ in ev_nf if "fetch" in k_ or k_.startswith("held")], (st_nf.get("follows"), sorted(ev_nf.unread), list(ev_nf)))
    # (3) the seam on a clone the rig writes: a supervisor built as run() builds it, no birth commit set by hand
    cl = tmp / "born"
    g(tmp, "clone", "-q", str(origin), str(cl))
    cl_head = rev(cl)
    supC = Supervisor(live=cl, children=[], notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: None), port=0)   # no code duty handed in: it makes its own and reads the heads, as run() does
    codeC = supC.code
    check("a supervisor built the way run() builds it knows its birth commit: the clone's head as the rig reads it with its own git call", bool(cl_head) and supC.born == cl_head, (supC.born, cl_head))
    supU = Supervisor(live=cl, children=[], code=Code(cl, slog, "origin"), notifier=Notifier(slog, send=lambda s_, b_: None, popup=lambda t_, b_: None), port=0)
    check("a code duty handed in keeps what its maker gave it: one never read has no head, so no birth commit and nothing is ever marked", supU.born is None and supU.code.head is None and supU.loaded_changed == [] and supU.reload is None, (supU.born, supU.code.head))
    supC.code_last = time.time()                                        # the code duty is not started: nothing fetches or lands here
    diff_asks = []
    git_real = codeC.git
    def git_counted(*a, **k):
        if a and a[0] == "diff":
            diff_asks.append(a)
        return git_real(*a, **k)
    codeC.git = git_counted
    (cl / "notes_rig.txt").write_text("a file no module is loaded from\n"); g(cl, "add", "notes_rig.txt"); g(cl, "commit", "-q", "-m", "notes")
    codeC.refresh_heads()
    supC.tick(); supC.tick()
    check("a head whose changed files meet no loaded file marks nothing, and git is asked once for that head", supC.reload is None and supC.loaded_changed == [] and len(diff_asks) == 1, (supC.reload, diff_asks))
    (cl / "app").mkdir(exist_ok=True)                                   # the clone of the rig's own origin holds no app/: the rig writes the file a loaded module's name stands for
    (cl / "app" / "landing.py").write_text("# a file the rig wrote under a loaded module's name\n", encoding="utf-8"); g(cl, "add", "app/landing.py"); g(cl, "commit", "-q", "-m", "landing")
    codeC.refresh_heads()
    supC.tick()
    check("a head whose changed files meet a loaded file marks the supervisor, in words naming both commits and the file",
          supC.reload and cl_head[:7] in supC.reload and rev(cl)[:7] in supC.reload and "app/landing.py" in supC.reload and "notes_rig.txt" not in supC.reload and supC.loaded_changed == ["app/landing.py"], supC.reload)
    supC.reload = None
    supC.tick(); supC.tick()
    check("git is asked once per head, not per tick", len(diff_asks) == 2, diff_asks)
    # (4) a pull under way and a head that cannot be read mark nothing
    supC.reload = None; supC.code_busy = True
    supC.tick()
    check("a pull under way (the code duty busy) marks nothing, though a loaded file differs", supC.reload is None, supC.reload)
    supC.code_busy = False
    head_C = codeC.head; codeC.head = None
    supC.tick()
    check("a head that cannot be read marks nothing", supC.reload is None and supC.loaded_changed == [], (supC.reload, supC.loaded_changed))
    codeC.head = head_C
    (cl / "notes_rig2.txt").write_text("a second file no module is loaded from\n"); g(cl, "add", "notes_rig2.txt"); g(cl, "commit", "-q", "-m", "notes two")
    codeC.refresh_heads()
    asks_before = len(diff_asks)
    loaded_real = globals()["loaded_files"]
    def loaded_raises():
        raise OSError("a path the rig says cannot be placed")
    globals()["loaded_files"] = loaded_raises
    try:
        raised = None
        try:
            supC.reload = None; supC.tick(); supC.tick()
        except Exception as ex:
            raised = ex
        said_failing = any("judging the head failed: a path the rig says cannot be placed" in l_ for l_ in tail(supC.log.path, 20))
        check("A RAISE WHILE JUDGING THE HEAD IS SAID AND THE LOOP LIVES: tick does not raise, nothing is marked, the log holds the line, and git is not asked again before the heads are read again",
              raised is None and supC.reload is None and supC.loaded_changed == [] and said_failing and len(diff_asks) == asks_before + 1, (raised, supC.reload, supC.loaded_changed, said_failing, len(diff_asks) - asks_before))
    finally:
        globals()["loaded_files"] = loaded_real
    codeC.refresh_heads()
    supC.tick()
    check("the heads read again, the same head is judged and marks as before", supC.reload and "app/landing.py" in supC.reload and supC.loaded_changed == ["app/landing.py"], (supC.reload, supC.loaded_changed))
    supC.reload = None
    page =urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=5).read().decode("utf-8")
    check("the page is served", "Orchard supervisor" in page)
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/log/nope" % port, timeout=5)
        check("an unknown log is a 404", False)
    except urllib.error.HTTPError as e:
        check("an unknown log is a 404", e.code == 404)
    sup.http.shutdown()
    wn = Supervisor.what_next
    check("THE RUNBOOK LINE: a broker refusal says fix the cause, resume at any hour; positions disagreeing say compare and fix; a code failure says tell Claude; a red gate says the live code is unchanged",
          "fix the cause, then resume from the pane - at any hour" in wn("book alpha halted", "broker: IBKR refused the order: At the open order can not be executed.")
          and "Compare the ledger" in wn("book b halted", "positions disagree: ledger {}, broker {'A': 1}")
          and "tell Claude" in wn("book b halted", "TypeError: place() takes 3 positional arguments") and "unchanged" in wn("gate red 1c0c8d5", "FAIL x"))
    # A BOOK IN TROUBLE IS TOLD BY ITS KIND (the 2026-12-13 alerts: a broker that timed out was told seven times as a ledger that does not replay):
    # the row carries the kind the trader wrote where the failure was caught, and the runbook line is chosen by it
    import ast
    import scratch
    tk_src = (ROOT / "app" / "trader.py").read_text(encoding="utf-8")
    trader_kinds = next(ast.literal_eval(n.value) for n in ast.parse(tk_src).body if isinstance(n, ast.Assign) and any(getattr(x, "id", None) == "TROUBLE_KINDS" for x in n.targets))
    check("the trouble kinds the trader writes are the ones the runbook tells: each has its line (a halt's is the halt's own)", set(trader_kinds) == set(Supervisor.TROUBLE_NEXT) | {"halt"}, (trader_kinds, sorted(Supervisor.TROUBLE_NEXT)))
    kb = Path(scratch.folder(prefix="orchard-kinds-"))
    rows_k = {}
    for kind_k, reason_k in (("error", "fills: TypeError: settle() takes 2 positional arguments"), ("ledger", "an error: Unreplayable: ledger b: a fill with side 'X'"), ("halt", "positions disagree two rounds running: (ledger, broker) {}")):
        (kb / kind_k).mkdir()
        (kb / kind_k / "state.json").write_text(json.dumps({"schema": "v3", "n": 1, "state": {"status": "halted" if kind_k == "halt" else "running", "reason": reason_k if kind_k == "halt" else ""}}), encoding="utf-8")
        (kb / kind_k / "trouble.json").write_text(json.dumps({"at": "2026-12-13 15:00:00", "kind": kind_k, "reason": reason_k}), encoding="utf-8")
        rows_k[kind_k] = Supervisor.book_row(kb / kind_k)
    told = {k: wn("book %s %s" % (k, r["status"]), r["reason"], r.get("trouble")) for k, r in rows_k.items()}
    check("A BOOK IN TROUBLE IS TOLD BY ITS KIND: the row is in trouble with the kind its file says; an error nobody foresaw is told as one (tell Claude, nothing halted) and never as the ledger; a ledger that cannot be replayed is told as the ledger; a halt is told by the halt's own line",
          all(r["status"] == "in trouble" and r["trouble"] == k for k, r in rows_k.items())
          and "error nobody foresaw" in told["error"] and "does not replay" not in told["error"] and "does not replay" in told["ledger"] and "Compare the ledger" in told["halt"] and "does not replay" not in told["halt"], told)
    gl = subprocess.run([PY, str(Path(__file__).resolve()), "--gate-list"], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    declared = json.loads(gl.stdout) if gl.returncode == 0 else {}
    check("the commit declares its gate: --gate-list says this file's rigs and suite, which the gate runs in the commit's worktree",
          declared.get("rigs") == list(GATE_RIGS) and declared.get("suite") == GATE_SUITE and declared.get("nightly") == list(GATE_NIGHTLY)
          and all((ROOT / r.split()[0]).exists() for r in GATE_RIGS + GATE_NIGHTLY), (gl.returncode, gl.stderr[-200:]))
    tr = Path(scratch.folder(prefix="orchard-rigs-"))
    try:
        for f_, body_ in (("app/x_rig.py", "pass\n"), ("library/a.py", "def _selftest():\n    pass\n"), ("library/b.py", "def f():\n    return 'FAIL'\n"),
                          ("library/c.py", 'if __name__ == "__main__":\n    print("FAIL")\n'), ("app/sub/h.py", "import sys\nif '--selftest' in sys.argv:\n    pass\n")):
            (tr / f_).parent.mkdir(parents=True, exist_ok=True)
            (tr / f_).write_text(body_, encoding="utf-8")
        hand_ = rigs_unplaced(tr, (("app/x_rig.py", "library/a.py"), ("library/a.py", "library/a.py --selftest"), ("library/b.py",)))
    finally:
        shutil.rmtree(tr, ignore_errors=True)
    check("A RIG IS FOUND FROM THE FILE ITSELF: a *_rig.py, a selftest, a --selftest word, a __main__ that says FAIL - and a file named on no list, on two, or holding no rig is said by name",
          hand_ == {"library/c.py": "holds a rig no list names", "app/sub/h.py": "holds a rig no list names", "library/a.py": "named 2 times", "library/b.py": "named, holds no rig"}, hand_)
    unplaced = rigs_unplaced(ROOT, (GATE_RIGS, GATE_NIGHTLY, tuple(GATE_BY_HAND)))
    check("EVERY RIG IS ON ONE LIST: each file of the product's code that holds a rig is named exactly once - the gate's, the nightly's, or by hand with its reason",
          not unplaced and all(GATE_BY_HAND.values()), unplaced)
    # (h) the gate itself, through run_gate and run_nightly: a constructed commit's own gate list and suite, nothing of git's
    gw = Code(ROOT, Log("rig"), "origin", gate_cmds=None)
    told = {"body": "", "rig": "print('PASS the rig')", "suite": 'import pathlib, sys; pathlib.Path("asked.txt").write_text(" ".join(sys.argv[1:])); print("RESULT: 1/1 passed")',
            "harness": 'import pathlib; pathlib.Path("harnessed.txt").write_text("ran"); print("RESULT: ALL PASS")'}

    def fake_git(*args, timeout=60):
        if args[:2] == ("worktree", "add"):
            wt_ = Path(args[3]) / "app"
            wt_.mkdir(parents=True, exist_ok=True)
            (wt_ / "supervisor.py").write_text("""print('{"rigs": ["app/rig.py"], "suite": "app/suite.py --port 1", "nightly": ["app/harness.py"]}')""", encoding="utf-8")
            (wt_ / "rig.py").write_text(told["rig"], encoding="utf-8")
            (wt_ / "harness.py").write_text(told["harness"], encoding="utf-8")
            (wt_ / "suite.py").write_text(told["suite"], encoding="utf-8")
        return 0, (told["body"] + "\x00" if args[0] == "log" else ""), ""
    gw.git = fake_git
    gw.nightly = {"suite_secs": 2076.2}
    sha_c = "c" * 40

    def gated(body):
        told["body"] = body
        asked_ = sup_dir() / "gate" / "asked.txt"
        res_ = gw.run_gate(sha_c, "b" * 40)
        return res_, (asked_.read_text(encoding="utf-8") if asked_.exists() else None)
    r_all, a_all = gated("a change\n\nProves: all\n")
    r_none, a_none = gated("a change\n\nProves: none\n")
    r_steps, a_steps = gated("a change\n\nProves: a step || another\n")
    r_mute, a_mute = gated("a change without the line\n")
    check("THE GATE REFUSES 'Proves: all' IN ITS OWN WORDS, BEFORE A RIG RUNS: red, nothing run, the suite not asked", not r_all["ok"] and r_all["rigs"] == 0 and a_all is None
          and "'Proves: all' goes to the nightly" in r_all["tail"][0], r_all)
    check("...'Proves: none' runs the commit's rigs alone; named steps run the commit's own suite on them and tell it the cap, the measured length and as long again",
          r_none["ok"] and r_none["rigs"] == 1 and a_none is None and r_steps["ok"] and r_steps["rigs"] == 2 and a_steps == "--port 1 --only a step || another --timeout 4152", (r_none, r_steps, a_steps))
    check("THE GATE READS A RIG'S PASS FROM KEEPING: the first gate ran the commit's rig and kept its pass, the next, on the same bytes, read it and ran the suite alone - said so in the verdict and in the log, the rig by name",
          r_none["kept"] == 0 and r_steps["kept"] == 1 and rig_runs.count_said(r_steps) == "2 rigs: 1 ran, 1 read from keeping"
          and any("app/rig.py: nothing it read has changed since it passed at" in ln for ln in tail(Log("gate").path, 60)) and any("(2 rigs: 1 ran, 1 read from keeping, " in ln for ln in tail(Log("rig").path, 400)), (r_none, r_steps))
    check("...a push naming nothing is refused as before, with no word of the whole suite", not r_mute["ok"] and r_mute["rigs"] == 0 and a_mute is None
          and "name no suite steps" in r_mute["tail"][0] and "Proves: all" not in r_mute["tail"][0], r_mute)
    told["suite"] = 'import pathlib, sys, time; pathlib.Path("asked.txt").write_text(" ".join(sys.argv[1:])); time.sleep(0.2); print("RESULT: 1/1 passed")'
    n_done = gw.run_nightly(sha_c, 7)
    a_night = (sup_dir() / "nightly" / "asked.txt").read_text(encoding="utf-8")
    check("THE NIGHTLY RUNS THE WHOLE SUITE AT THE CAP AND KEEPS WHAT IT MEASURED: no steps named, the cap told; a finished run's own seconds are the next length, kept on disk",
          n_done["ok"] and a_night == "--port 1 --timeout 4152" and 0.1 < n_done["suite_secs"] < 60 and gw.nightly["suite_secs"] == n_done["suite_secs"]
          and fileio.read_json(gw.nightly_kept)["suite_secs"] == n_done["suite_secs"], (a_night, n_done))
    import modes as _words
    asked_of = [GATE_SUITE.split()[1:] + gate_suite("a step || another", 2076.2)[0], GATE_SUITE.split()[1:] + a_night.split()[2:], ["--selftest"]]
    check("EVERY WORD THE GATE AND THE NIGHTLY SAY TO THE SUITE IS ONE IT KNOWS: the gate's run of named steps and the nightly's whole run, each read by the suite's own table",
          [modes.read(w, _suite.MODES) for w in asked_of] == [("--run", {"--port": 8805, "--only": "a step || another", "--timeout": 4152}), ("--run", {"--port": 8805, "--timeout": 4152}), ("--selftest", {})], asked_of)
    harnessed = (sup_dir() / "nightly" / "harnessed.txt").exists()
    told["rig"] = "import os, sys\nif os.environ['ORCHARD_DATA'].startswith(%r):\n    print('FAIL the rig')\n    sys.exit(1)\nprint('PASS the rig')" % str(sup_dir() / "nightly")
    held_ = lambda: len(list(rig_table().rglob("*.json")))
    passed_, before_ = gated("a change\n\nProves: none\n")[0], held_()
    n_rig, after_ = gw.run_nightly(sha_c, 11), held_()
    again_ = gated("a change\n\nProves: none\n")[0]
    told["rig"] = "print('PASS the rig, another')"
    all_ = gw.run_nightly(sha_c, 12)
    check("THE NIGHTLY RUNS EVERY RIG FROM NOTHING: a rig that passes at a gate and is red there on the same bytes makes the night red by name, its failing line carried, its kept pass withdrawn and said, so the next gate runs it; "
          "the suite ran beside it; a green nightly keeps no pass",
          passed_["ok"] and passed_["kept"] == 0 and not n_rig["ok"] and n_rig["tail"][0] == "RED: app/rig.py (exit 1)" and n_rig["tail"][1].startswith("app/rig.py: red here, though a pass of it kept at")
          and "app/rig.py: FAIL the rig" in n_rig["tail"] and "the suite: RESULT: 1/1 passed" in n_rig["tail"] and after_ == before_ - 1 and again_["ok"] and again_["kept"] == 0
          and all_["ok"] and held_() == before_, (passed_, n_rig, before_, after_, again_, all_["tail"], held_()))
    told["harness"] = 'import sys; print("FAIL /route reads past the instance\'s moment"); print("RESULT: FAIL"); sys.exit(1)'
    n_red = gw.run_nightly(sha_c, 9)
    check("THE NIGHTLY RUNS THE COMMIT'S HARNESSES BESIDE THE SUITE: each declared one ran in the nightly worktree; a red harness makes the night red, its failing lines in the tail",
          harnessed and n_done["ok"] and not n_red["ok"] and "app/harness.py: FAIL /route reads past the instance's moment" in n_red["tail"], (harnessed, n_red))
    glog_ = Log("gate").path
    n_words = lambda: glog_.read_text(encoding="utf-8").splitlines()[-1]
    told["harness"] = 'import sys\nprint("standing at the moment")\ndef moments():\n    raise ValueError("an instance stands where no stored candle straddles its moment")\nmoments()'
    n_died = gw.run_nightly(sha_c, 10)
    died_log = n_words()
    cap_was, NIGHTLY_CAP = NIGHTLY_CAP, 10
    told["harness"] = 'import time; print("asking /route", flush=True); time.sleep(300)'
    try:
        n_capped = gw.run_nightly(sha_c, 10)
    finally:
        NIGHTLY_CAP = cap_was
    told["harness"] = 'print("RESULT: ALL PASS")'
    told["suite"] = 'raise RuntimeError("the suite died before its first step")'
    n_suite = gw.run_nightly(sha_c, 10)
    check("A NIGHTLY COMMAND THAT DIES SAYS WHY, the suite and a harness by one rule: the first line names the red command, its traceback's error is carried under its name beside the green one's RESULT, and the log's verdict names it",
          not n_died["ok"] and n_died["tail"][0] == "RED: app/harness.py (exit 1)" and "the suite: RESULT: 1/1 passed" in n_died["tail"]
          and "app/harness.py: ValueError: an instance stands where no stored candle straddles its moment" in n_died["tail"] and "RED: app/harness.py (exit 1)" in died_log
          and n_suite["tail"][0] == "RED: the suite (exit 1)" and "the suite: RuntimeError: the suite died before its first step" in n_suite["tail"], (n_died["tail"], died_log, n_suite["tail"]))
    check("...one ended at its cap carries the last it said and that it was ended; one that says FAIL carries its FAIL and RESULT lines alone",
          n_capped["tail"] == ["RED: app/harness.py (exit 124)", "the suite: RESULT: 1/1 passed", "app/harness.py: asking /route", "app/harness.py: FAIL the rig did not finish within 10 s - its process tree was ended"]
          and n_red["tail"] == ["RED: app/harness.py (exit 1)", "the suite: RESULT: 1/1 passed", "app/harness.py: FAIL /route reads past the instance's moment", "app/harness.py: RESULT: FAIL"], (n_capped["tail"], n_red["tail"]))
    told["harness"] = 'print("RESULT: ALL PASS")'
    told["suite"] = 'import sys; print("FAIL the suite did not finish within 1 s (0 steps logged)"); sys.exit(1)'
    gw.nightly = {"suite_secs": 2076.2}
    n_hung = gw.run_nightly(sha_c, 8)
    _versions_rig(check, tmp, py)
    _handed_rig(check, tmp, py)
    _first_landing_rig(check, tmp, py)
    _world_for_rig(check, tmp, py)
    _fill_rig(check, tmp, py)
    _probe_rig(check, tmp)
    _asked_rig(check)
    check("...a run that said no RESULT is red and measured nothing: the length before it stands, so the next cap is no higher", not n_hung["ok"] and n_hung["suite_secs"] == 2076.2 and gw.nightly["suite_secs"] == 2076.2, n_hung)
    _under_way_rig(check, gw, told, sha_c)
    print("RESULT:", "ALL PASS" if not fails else "FAIL: " + ", ".join(fails))
    return not fails


if __name__ == "__main__":
    mode, opt = modes.asked(sys.argv[1:], MODES, "app/supervisor.py")   # a word it does not know, or none: refused, named, nothing started
    if mode == "--gate-list":
        print(json.dumps({"rigs": list(GATE_RIGS), "suite": GATE_SUITE, "nightly": list(GATE_NIGHTLY)}))
        sys.exit(0)
    if mode == "--gate-rigs":
        got = gate_rigs(opt["worktree"])
        print("GATE RIGS: %s - %s in %ss%s" % ("ALL PASS, nothing left" if got["ok"] else "RED", rig_runs.count_said(got), got.get("secs", 0), "" if got["ok"] else ": " + " | ".join(got["tail"][:3])), flush=True)
        sys.exit(0 if got["ok"] else 1)
    if mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    if mode == "--wait-alert":
        wait_alert(opt.get("--from"))
        sys.exit(0)
    if mode == "--set-notify":
        set_notify()
        sys.exit(0)
    if mode == "--follow":
        follow()
        sys.exit(0)
    if mode == "--stop":
        stop()
        sys.exit(0)
    if mode == "--install-service":
        install_service()
        sys.exit(0)
    if mode == "--run":
        env.stand_as(env.BACKGROUND)                              # THE SUPERVISOR IS THE MACHINE'S: the keeper loop that starts it never changes and names nothing, so its run says where it stands, and its own commands stand with it
        run(port=opt.get("--port", PORT), server_port=opt.get("--server-port", SERVER_PORT), trader="--no-trader" not in opt)
    raise SystemExit("app/supervisor.py: %s is in its table of modes but nothing here does it" % mode)
