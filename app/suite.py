# -*- coding: utf-8 -*-
"""THE UI SUITE, HEADLESS (2026-09-26, the environments: the live app, the
suite in the gate): a VERIFY instance of the app server on a spare port - its own state, the sim standing in for every IBKR book,
no data worker - and Playwright's Chromium at 1600 x 1000 on /?selftest=1 (app/selftest.js drives the real controls). The suite's
own record is read back: one line per step, the exit code the verdict.

  python app/suite.py --run                a check before a push: its server on a port the system gives, its state its own (under .local/verify,
                                           named by its process, removed with its server or by a later run once that process
                                           has ended: own_state), the machine's price data
  python app/suite.py --run --port 8805    the gate's run, on the gate's own port (the supervisor sets ORCHARD_LOCAL
                                           to the live data and ORCHARD_STATE to its suites' own, where their logs are kept across gates; the
                                           minute store locks its writes across processes)
THE SUITE TESTS ONLY THE SERVER IT STARTS (2026-10-02, after a red gate): a server already there would answer the readiness check in its
place and then be killed by the new one's start (serve._free_port), the page landing in the gap; worse, a page served by it would test
other code. A SUITE TALKS ONLY TO THE SERVER IT STARTED (two suites at once both reached for one port): with no --port its
server asks the system for one (serve.py on port 0) and the suite reads which, from the system's table of listeners - the first-born
process of the tree it started that listens (listener_of) - so two suites cannot meet on a port; a port asked with --port that another
process holds is refused before anything starts, naming the holder. And before the first step the listener on its port must be one
process of the tree it started (owned, from procs.port_owners and procs.tree), said in its log; anything else is a refusal, never a run -
and so again once a step has had the server stopped and started. Run: python app/suite.py --selftest
THE SUITE STANDS ON THE FROZEN WORLD (2026-10-31): its server is a proving instance (app/proving.py) - the machine's data as of the
end of the world's last candle, every read cut there, nothing asked of the archive or a feed, its kept derivations in the proving home -
and the page reads its now from it (instanceNow: the instance's now, standing at that moment). Nothing it reads changes under it and nothing of the live
server's is held: it waits for nothing, warms nothing from the feed, and runs beside a live session.
  a word it does not know, or none, is refused with the words it knows, and nothing is started (MODES, modes.py)
  options of --run: --port N (default: a port the system gives; the gate's own, 8805)  --keep (leave the server and its state up afterwards)
           --only "<a>||<b>" (the steps whose name holds any of the parts)
           --timeout S (the suite's budget, default its cap: suite_cap)
EVERY RUN KEEPS ITS LOGS (2026-11-04: language met two once-reds and could hand over nothing but the step's note, the suite logging only wire failures and the next run taking the server's log with it; a once-red without its log never gets a mechanism): each run's result, every line it said, and its server's whole log with the wire lines among them, under one name in the suite's own state's logs/suite (paths.STATE: the supervisor gives the gate's and the nightly's one folder of its own, suite_state): <moment>-<code>.result.txt and .server.log, the gate's and the nightly's as any other. The last RUNS_KEPT runs stay.
THE SUITE'S CAP IS ITS MEASURED LENGTH AND AS LONG AGAIN (2026-11-04, the gate judged by its own clock): the budget was a number typed by hand, 2400 s
against a whole suite measured at 1253 s on a quiet night and 2076 s on a busy one, and the gate's own limit sat above it where it could never fire. A
cap only says a run has hung: it is what the last whole suite this machine finished took (the supervisor's nightly run keeps that length) and as long
again, so a machine busy with other work never reddens a run that is still landing its steps.

A RED STEP KEEPS WHAT IT SAW: the page records itself at every red verdict, and the suite copies the step's frames - from its start, and
the frame the page stood on as it began - out of its server's ring beside the run's logs (<run>.red/<n>-<step>/: the frames, frames.txt,
step.txt) the moment it reads the red, and once more before the server goes. A once-red step is explained by what it saw, never only by
what it said.
THE QUARANTINE (2026-11-05: a red gate must mean something): app/suite_known.txt lists steps that fail today, each with its owner, the date it expires and its mechanism. A step in it that fails is printed as
QUARANTINED and does not fail the run; a step outside it does, and so does one past its date, for a quarantine that never ends is a failure nobody reads. While any stand the gate's line says so and never ALL PASS.
"""
import json
import re
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))   # THE one hop: app -> library (the key step and the warm-up both import from it)
import modes  # noqa: E402
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import scratch  # noqa: E402
KNOWN = HERE / "suite_known.txt"
MODES = {"--run": {"--port": int, "--only": str, "--timeout": int, "--keep": None}, "--selftest": {}}   # every word this program knows (modes.py)
SUITE_UNMEASURED = 3600                                  # seconds: the budget of a machine whose nightly has not finished a whole suite yet
RUNS_KEPT = 64                                           # the runs whose logs stay: a day and more of gates, the suites beside them and the nightly


def measured(path=None):
    """THE SUITE'S MEASURED LENGTH (seconds): what the last whole suite this machine finished took (nightly.json's suite_secs, kept by the
    supervisor's nightly run), None before one has."""
    import fileio
    import paths
    try:
        return fileio.read_json(Path(path) if path else paths.LOCAL / "supervisor" / "nightly.json").get("suite_secs")
    except (OSError, ValueError):
        return None


def suite_cap(length):
    """The suite's budget in seconds from its measured length: that length and as long again; SUITE_UNMEASURED before one is measured."""
    return 2 * int(length) if length else SUITE_UNMEASURED


def quarantine(path=None, today=None):
    """Every line of the list: <a step's name or its beginning> | <its owner> | <the date it expires> | <its mechanism>. -> those whose date has not passed, each {step, owner, until, why}. A line short of any of them is refused: an entry with no owner is how a failure stood for five weeks."""
    path = KNOWN if path is None else path
    today = time.strftime("%Y-%m-%d") if today is None else today
    out = []
    for ln in (path.read_text(encoding="utf-8").splitlines() if path.exists() else []):
        if not ln.strip() or ln.startswith("#"):
            continue
        got = [x.strip() for x in ln.split(" | ")]
        if len(got) != 4 or not all(got) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", got[2]):
            raise ValueError("a quarantined step states its owner, the date it expires and its mechanism: %r" % ln[:120])
        if got[2] >= today:
            out.append({"step": got[0], "owner": got[1], "until": got[2], "why": got[3]})
    return out


def verdict(result, fails, stand, missed):
    """THE RUN'S VERDICT, ONE FACT SAID TWICE BY ONE FUNCTION: (ok, its last line). ok only when nothing failed - no step, and no ask of the warm-up
    (`missed`: [(what, the server's words)], proving.warm); a step in quarantine alone does not fail it. The line says ALL PASS only when it is ok and
    nothing stands in quarantine. The run logs the line and exits by ok, so the line and the exit cannot disagree."""
    held = (result["total"] - result["passed"]) - len(fails)
    ok = not fails and not missed
    last = ""
    if ok:
        last = " · ALL PASS" if not stand else " · PASS, %d IN QUARANTINE (the first expires %s)" % (len(stand), min(q["until"] for q in stand))
    warmed = "" if not missed else " · the warm-up's asks that answered an error: %s" % " · ".join(what for what, _words in missed)
    return ok, "RESULT: %d/%d passed · %d quarantined · %d new failures%s%s" % (result["passed"], result["total"], held, len(fails), warmed, last)


def is_known(name, prefixes):
    return any(name.startswith(q["step"]) for q in prefixes)


def listener_of(root, port=None, secs=180, gone=lambda: False):
    """THE SUITE'S SERVER'S PORT, read from the system: the first-born process of the tree the suite started (procs.tree: through the
    interpreter's launcher) that listens - on `port` when one was asked, else on the one port the system gave it (its compute children,
    born after it, listen on their own) -> (port, its Proc), or None past `secs` or once `gone()` (the server ended)."""
    import procs
    t0 = time.time()
    while time.time() - t0 < secs and not gone():
        for q in sorted(procs.tree(root), key=lambda q_: q_.born):
            ports = procs.listens(q)
            if ports:
                if port is None and len(ports) == 1:
                    return ports[0], q
                if port in ports:
                    return port, q
                break
        time.sleep(0.5)
    return None


def owned(port, root):
    """A SUITE TALKS ONLY TO THE SERVER IT STARTED: the listener on its port is one process, and of the tree it started -> (whether, the words
    said in its log either way)."""
    import procs
    held, ours = procs.port_owners(port), procs.tree(root)
    if len(held) == 1 and held[0] in ours:
        return True, "the listener on port %d is the server this suite started: %s (of its process %s)" % (port, procs.said(held[0]), procs.said(root))
    return False, "port %d is held by %s, not by the server this suite started (%s) - the suite talks only to the server it starts" % (
        port, ", ".join(map(procs.said, held)) or "no one", ", ".join(map(procs.said, ours)) or "no longer running")


def stop_whole(p):
    """A SUITE'S SERVER IS STOPPED WHOLE (procs.kill_tree): the process and every process it started (its compute children), under the
    open page and at the run's end alike -> (how many processes its tree was, the pids of it still running), read from the system."""
    import procs
    whole = procs.tree(procs.of(p.pid))                     # the process and its descendants by birth, each its pid and its moment
    kinds = procs.kinds(whole)
    procs.kill_tree(whole[0] if whole else procs.of(p.pid))
    p.wait(timeout=30)
    return len(whole), procs.alive(whole), kinds


def wait_up(port, secs=180):
    """The server on `port` answers: any reply is an answer - a refusal in its own words (an instance that waits on the supervisor's run, a
    dataset not there) is the server up and saying so, read by whoever asks next; no reply past `secs` -> False."""
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/datastatus" % port, timeout=5).read()
            return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            time.sleep(1.0)
    return False




def run_logs(folder, code):
    """The two files of a run that begins now, (result, server's log), and the oldest runs beyond RUNS_KEPT swept. The moment's in the name, so names sort by when.
    TWO SUITES AT ONCE: the sweep is one at a time across processes (a lock beside the folder - two sweeps removing the same old run met a file
    the other was removing, and Windows refused it: the second suite died before its first line), and a run's name holds its process, so two
    runs begun in one second of one code never write one file.
    THE SWEEP TAKES ENDED RUNS ONLY: a run's files are its own while it lives. An old run is taken whole or not at all - each of its files (its
    red steps' folder too) moved aside first, a rename in its folder that Windows refuses for a file another process holds open; one refused,
    the ones moved go back and the run stays whole for a later sweep; all moved, they are removed. The sweep never raises for a run in use."""
    import fileio
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(folder.parent / (folder.name + ".sweep.lock")):
        stems = sorted({q.name.split(".")[0] for q in folder.iterdir()})
        for stem in stems[:max(0, len(stems) - (RUNS_KEPT - 1))]:
            moved = []
            try:
                for q in sorted(folder.glob(stem + ".*")):
                    aside = q.with_name(q.name + ".swept")
                    q.rename(aside)
                    moved.append((q, aside))
            except OSError:
                for q, aside in reversed(moved):            # the run is in use: every file back where it was
                    aside.rename(q)
                continue
            for _q, aside in moved:
                if aside.is_dir():
                    shutil.rmtree(aside)                    # a run's red steps' folder goes with it
                else:
                    aside.unlink()
    stem = "%s-%s-%d" % (time.strftime("%Y%m%d-%H%M%S"), str(code or "nocode")[:7], os.getpid())
    return folder / (stem + ".result.txt"), folder / (stem + ".server.log")


def keep_red(x, k, state, folder, now_ms=None):
    """A RED STEP KEEPS WHAT IT SAW (the module's doc): the step's frames from its start through now, and the one the page stood on as it
    began, out of its server's ring (`state`'s) into folder/<k>-<step>/, with step.txt - its name, its note in full, its moments. -> the frames kept."""
    import ring
    b = x.get("browser")
    if not b:
        return []
    began = int(x.get("began") or x.get("at") or 0)
    dest = Path(folder) / ("%02d-%s" % (k, re.sub(r"[^A-Za-z0-9]+", "-", x.get("name") or "").strip("-")[:60]))
    kept = ring.keep(b, began, int(time.time() * 1000) if now_ms is None else int(now_ms), dest, state=state)
    when = lambda ms: (time.strftime("%H:%M:%S", time.localtime(ms / 1000)) + ".%03d" % (ms % 1000)) if ms else "?"
    (dest / "step.txt").write_text("%s\nbegan %s, its verdict %s (%s s), the page's ring %s: %d frames kept\n\n%s\n" % (x.get("name"), when(began), when(int(x.get("at") or 0)), x.get("secs"), b, len(kept), x.get("note") or ""), encoding="utf-8")
    return kept


def own_state(home, lock):
    """A RUN'S STATE FOLDER SAYS WHOSE IT IS: <home>/suite-<the run's process as said>, made afresh, and its file `users` lists every process
    that uses it, as said - the run at its making, then each server it starts (use_state: a server kept with --keep outlives its run, on this
    folder). Under the sweep's lock, every folder of home none of whose users runs is removed first (a run ended from outside leaves its
    folder; the next run takes it away, never one a living run or a kept server uses). -> the folder."""
    import fileio
    import procs
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(lock):
        for q in home.glob("suite-*"):
            try:
                users = fileio.read_text(q / "users").split()
            except OSError:
                users = []                                       # a folder that lists no one is no one's
            if q.is_dir() and all(procs.heard(u) is None or procs.gone(procs.heard(u)) for u in users):   # only what is provably no one's: a user this process may not read is not gone
                shutil.rmtree(q, ignore_errors=True)
        mine = home / ("suite-" + procs.said(procs.me()))
        shutil.rmtree(mine, ignore_errors=True)
        mine.mkdir()
        fileio.write_text(mine / "users", procs.said(procs.me()) + "\n")
    return mine


def use_state(folder, p, lock):
    """A process that uses a run's state folder (its server, once started) joins the folder's users, under the sweep's lock (own_state)."""
    import fileio
    import procs
    with fileio.FileLock(lock):
        users = fileio.read_text(Path(folder) / "users")
        fileio.write_text(Path(folder) / "users", users + procs.said(p) + "\n")


def run(port=None, keep=False, timeout=None, log=print, only=None):
    """THE SUITE, ITS LOGS KEPT (the module's doc): every line said goes to the run's result as it is said, so a run ended from outside keeps what it had."""
    import paths
    import procs
    if timeout is None:
        timeout = suite_cap(measured())
    result, server = run_logs(paths.STATE / "logs" / "suite", procs.head(ROOT))   # THE SUITE'S OWN RECORD: under its state (the gate's and the nightly's: the supervisor's suite_state), never a data root's
    with open(result, "a", encoding="utf-8") as out:
        def said(line):
            out.write(str(line) + "\n")
            out.flush()
            log(line)
        said("this run's logs: %s and .server.log" % result.with_suffix("").with_suffix(""))
        left = []                                        # the server's processes still running after the run stopped it (stop_whole)
        return _run(port, keep, timeout, said, only, server, left) and not left


def _run(port, keep, timeout, log, only, server_log, left):
    import proving
    import paths
    import procs
    swept = paths.STATE / "logs" / "suite.sweep.lock"            # the lock its folder's sweep and its users are written under: the suite's own record, beside its logs
    restarted = None                                             # a server started under the open page, its listener not yet read
    held = procs.port_owners(port) if port else []
    if held:
        log("FAIL port %d is held by %s - the suite talks only to the server it starts: give no --port (the system gives one) or another" % (port, ", ".join(map(procs.said, held))))
        return False
    env = proving.env()                                          # THE FROZEN WORLD: the server a proving instance - nothing to hold, nothing to warm from the feed
    proving.link_shared(log)
    now_ms = int(env["ORCHARD_NOW"])
    made = own_state(paths.verify_state(ROOT), swept)            # ITS SERVER'S STATE ITS OWN, beside the checkout it runs: a suite beside another in the same checkout writes nothing the other's server reads, and the suite's own state (its logs) is never its server's; removed with its server
    env.update(proving.prepare(made, now_ms))                    # its throwaway state (proving.prepare): a test's save or book never reaches the machine's
    env["PYTHONIOENCODING"] = "utf-8"
    state = Path(env["ORCHARD_STATE"])                           # its ring: the frames the page posts are kept there
    slog = open(server_log, "ab")
    start = lambda at: subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(at), "--verify", "--no-reload"], cwd=str(HERE), env=env, stdout=slog, stderr=subprocess.STDOUT,
                                        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    srv = start(port or 0)                                       # 0: serve.py binds the port the system gives
    use_state(made, procs.of(srv.pid), swept)
    log("the suite's cap: %d s" % timeout)
    log("the frozen world: the machine's data as of %s (the end of the world's last candle)" % time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now_ms / 1000)))
    fails, reds = [], []
    red_dir = Path(server_log).parent / (Path(server_log).name.split(".")[0] + ".red")
    known = quarantine()

    def kept_of(x, k):
        try:
            keep_red(x, k, state, red_dir)
        except Exception as ex:                                  # what could not be kept is said beside the step's line; the run goes on
            log("    (its frames could not be kept: %s)" % str(ex)[:200])
    try:
        got = listener_of(procs.of(srv.pid), port, gone=lambda: srv.poll() is not None)   # ITS PORT, read from the system: the one asked, or the one the system gave its server
        if got is None:
            log("FAIL the suite's server listened on %s within 180 s (see %s)" % ("port %d" % port if port else "no one port", slog.name))
            return False
        log("the suite's server: port %d, %s" % (got[0], "the one asked" if port else "the system's"))
        port = got[0]
        if not wait_up(port):
            log("FAIL the verify server did not answer on port %d (see %s)" % (port, slog.name))
            return False
        mine, words = owned(port, procs.of(srv.pid))             # BEFORE THE FIRST STEP: the listener on its port is the server it started
        log(("" if mine else "FAIL ") + words)
        if not mine:
            return False
        missed = proving.warm(port, log, whole=not only)          # the world steps' reads, asked before any timed step (2026-10-24); the whole suite's trees too (2026-11-05); an ask that answered no answer fails the run (2026-12-15)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            ctx = b.new_context(viewport={"width": 1600, "height": 1000}, color_scheme="dark")
            pg = ctx.new_page()   # THE SUITE TESTS THE DARK SCENE (2026-10-25): the page follows the system's colour scheme and Playwright's default is light; the steps read the scene the app was built in, and the colour-scheme step puts the light one on by itself
            from urllib.parse import quote
            pg.goto("http://127.0.0.1:%d/index.html?selftest=1&v=%d%s" % (port, int(time.time()), "&only=" + quote(only) if only else ""), wait_until="domcontentloaded", timeout=120000)   # --only <text>: the steps whose name holds it
            t0 = time.time()
            seen = 0
            result = None
            asked = None                                 # the last ask a step made of the runner (its number)
            while time.time() - t0 < timeout:
                time.sleep(3.0)
                try:
                    rec = pg.evaluate("() => ({log: (window.__selftestLog || []), res: window._selftest || null, wire: (window.__wireFails || []), ask: (window.__suiteAsk || null)})")
                except Exception as ex:
                    log("FAIL the page went away: %s" % str(ex)[:120])
                    return False
                for x in rec["log"][seen:]:
                    secs = (" · %.1fs" % x["secs"]) if x.get("secs") is not None else ""   # the step's seconds: where a run's time went
                    if x.get("ok"):
                        log("PASS " + x["name"] + secs)
                    elif is_known(x["name"], known):
                        log("QUARANTINED " + x["name"] + (" - " + x.get("note", "")[:140] if x.get("note") else "") + secs)
                        reds.append(x)
                        kept_of(x, len(reds))
                    else:
                        log("FAIL " + x["name"] + (" - " + x.get("note", "") if x.get("note") else "") + secs)   # the note in full: a failure's evidence is never cut
                        fails.append(x["name"])
                        reds.append(x)
                        kept_of(x, len(reds))
                seen = len(rec["log"])
                ask = rec.get("ask")
                if ask and ask.get("n") != asked:          # A STEP ASKS THE RUNNER FOR ITS SERVER (an ask the server did not answer waits at the door: the server stopped and started under the open page)
                    asked = ask.get("n")
                    if ask.get("what") == "stop":
                        n_, still, _kinds = stop_whole(srv)
                        said = "stopped" if not still else "refused: %d of its %d processes still run %s" % (len(still), n_, still)
                    elif ask.get("what") == "start":
                        srv = start(port)
                        restarted = procs.of(srv.pid)
                        use_state(made, restarted, swept)
                        said = "started"
                    else:
                        said = "refused: the runner stops and starts its server, nothing else (%r)" % ask.get("what")
                    log("    a step asked the runner to %s its server: %s" % (ask.get("what"), said))
                    pg.evaluate("(s) => { window.__suiteSaid = s; }", {"n": asked, "said": said})
                if restarted is not None and procs.port_owners(port):   # the server started under the open page, once anything listens on its port: it, or a refusal
                    mine, words = owned(port, restarted)
                    log("    " + ("" if mine else "FAIL ") + words)
                    if not mine:
                        return False
                    restarted = None
                if rec["res"]:
                    result = rec["res"]
                    break
            b.close()
        slow = sorted((x for x in (rec.get("log") or []) if x.get("secs") is not None), key=lambda x: -x["secs"])[:10]
        if slow:
            log("SLOWEST " + " · ".join("%.0fs %s" % (x["secs"], x["name"][:50]) for x in slow))   # the ten steps that took the most: a budget outlived is explained here
        if result is None:
            log("FAIL the suite did not finish within %d s (%d steps logged)" % (timeout, seen))
            return False
        for w in rec.get("wire") or []:
            log("WIRE a fetch failed at the network: " + w)   # information for the intermittent "Failed to fetch" - the verify server's log has the other side
        ok, line = verdict(result, fails, known, missed)
        log(line)
        return ok
    finally:
        for k_, x_ in enumerate(reds, 1):
            kept_of(x_, k_)                                      # once more before the server goes: a frame posted after the red was read
        if reds:
            log("the red steps' frames: %s" % red_dir)
        if not keep:
            n_, still, kinds_ = stop_whole(srv)                  # A SUITE'S SERVER IS STOPPED WHOLE: never the root alone (its compute children ran on after every run)
            left.extend(still)
            log(("the suite's server stopped whole: the %d processes it was (%s), none left" % (n_, ", ".join("%s %d" % kv for kv in sorted(kinds_.items())))) if not still
                else "FAIL the suite's server left %d of its %d processes running: %s" % (len(still), n_, still))
        slog.close()
        if not keep:
            shutil.rmtree(made, ignore_errors=True)


def _selftest():
    """A port held by another listener: the suite refuses before starting anything (no warm-up, no server), naming the holder. A SUITE TALKS
    ONLY TO THE SERVER IT STARTED: its server's port read from the system, and the listener on a port judged by the tree it started."""
    import socket
    import paths
    import procs
    procs.head = lambda root: "5e" * 20     # the commit a run's logs are named by: a hand one
    paths.stand_rig("orchard-suite-rig-")   # A RIG IS A PROOF ON HAND-MADE THINGS: the run's logs it makes go to a state of its own, never the root it was handed
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(16)
    p = held.getsockname()[1]
    lines = []
    try:
        refused = run(port=p, log=lines.append) is False and len(lines) == 2 and lines[1].startswith("FAIL port %d is held by %s" % (p, procs.said(procs.me())))
        taken = procs.port_owners(p) == [procs.me()]
    finally:
        held.close()
    free = not procs.port_owners(p)
    ok = refused and taken and free
    print(("PASS " if ok else "FAIL ") + "a port another process holds: the suite refuses before starting anything, naming the port and its holder; once released it is free", lines)
    # A SERVER AND ITS CHILD, by hand: a process that listens on a port the system gives (A), then starts a child that listens on its own (B) -
    # the suite's server and a compute child. And a port this process holds (F): another's server.
    kid = "import socket, sys, time; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(4); print(s.getsockname()[1], flush=True); time.sleep(120)"
    top = ("import socket, subprocess, sys, time; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(4); print(s.getsockname()[1], flush=True); "
           "subprocess.Popen([sys.executable, '-c', %r]); time.sleep(120)" % kid)
    srv = subprocess.Popen([sys.executable, "-c", top], stdout=subprocess.PIPE, text=True)
    other = socket.socket()
    other.bind(("127.0.0.1", 0))
    other.listen(4)
    f_ = other.getsockname()[1]
    try:
        root = procs.of(srv.pid)
        a_, b_ = int(srv.stdout.readline()), int(srv.stdout.readline())
        got, at_a = listener_of(root, secs=30), listener_of(root, a_, secs=30)
        not_there = listener_of(root, f_, secs=2)
        in_tree = got is not None and got[1] in procs.tree(root) and got[1] != root
        mine, said_mine = owned(a_, root)
        theirs, said_theirs = owned(f_, root)
        by_last = next(procs.listens(q) for q in sorted(procs.tree(root), key=lambda q_: -q_.born) if procs.listens(q))
        blind = bool(procs.port_owners(f_))                                  # the check removed - whatever listens taken - would take the other's
    finally:
        procs.kill_tree(procs.of(srv.pid))
        srv.wait(timeout=30)
        other.close()
    gone = listener_of(root, secs=30) is None
    read_ok = got is not None and got[0] == a_ and at_a is not None and at_a[0] == a_ and in_tree and not_there is None and by_last == [b_] and gone
    print(("PASS " if read_ok else "FAIL ") + "its server's port read from the system: the first-born listener of the tree it started, never its child's; none on a port it does not hold, none once it ended (the last-born would read the child's)", (a_, b_, got, at_a, not_there, by_last, gone))
    own_ok = mine and said_mine.startswith("the listener on port %d is the server this suite started" % a_) and not theirs and procs.said(procs.me()) in said_theirs and "not by the server this suite started" in said_theirs and blind
    print(("PASS " if own_ok else "FAIL ") + "the listener on its port is one process of the tree it started; a port another process holds is refused in words naming it (a check of whatever answers would take it)", (said_mine, said_theirs))
    ok = ok and read_ok and own_ok
    # A RUN'S STATE FOLDER SAYS WHOSE IT IS: a run ended from outside leaves its folder, a living run keeps its own; the next run removes the
    # first, never the second; a folder named by no process is no one's.
    with scratch.block() as td:
        home_, lock_ = Path(td) / "verify", Path(td) / "sweep.lock"
        makes = lambda: subprocess.Popen([sys.executable, "-c", "import sys, time; sys.path.insert(0, %r); import suite; print(suite.own_state(%r, %r), flush=True); time.sleep(60)" % (str(HERE), str(home_), str(lock_))],
                                         stdout=subprocess.PIPE, text=True)
        dead_, live_ = makes(), makes()
        dead_dir, live_dir = Path(dead_.stdout.readline().strip()), Path(live_.stdout.readline().strip())
        procs.kill_tree(procs.of(dead_.pid))
        dead_.wait(timeout=30)
        (home_ / "suite-nobody").mkdir()
        left_dead = dead_dir.is_dir()
        mine_ = own_state(home_, lock_)
        after_ = sorted(q.name for q in home_.iterdir())
        procs.kill_tree(procs.of(live_.pid))
        live_.wait(timeout=30)
        # A KEPT SERVER KEEPS ITS FOLDER: a run that starts a server, lists it and ends (--keep): its folder survives a later run while the
        # server runs, and goes once the server is ended. Broken on purpose (the server not listed), red.
        kept_ = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; sys.path.insert(0, %r); import suite, procs; f = suite.own_state(%r, %r); "
                                  "s = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); suite.use_state(f, procs.of(s.pid), %r); "
                                  "print(f, flush=True); print(procs.said(procs.of(s.pid)), flush=True)" % (str(HERE), str(home_), str(lock_), str(lock_))],
                                 stdout=subprocess.PIPE, text=True)
        kept_dir, kept_srv = Path(kept_.stdout.readline().strip()), procs.heard(kept_.stdout.readline().strip())
        kept_.wait(timeout=30)
        own_state(home_, lock_)
        while_up = kept_dir.is_dir()
        procs.kill_tree(kept_srv)
        own_state(home_, lock_)
        once_down = not kept_dir.is_dir()
    state_ok = left_dead and after_ == sorted([live_dir.name, mine_.name]) and mine_.name == "suite-" + procs.said(procs.me())
    print(("PASS " if state_ok else "FAIL ") + "a run's state folder is named by its process: one ended from outside leaves it, the next run removes it and no living run's", (left_dead, after_))
    kept_ok = while_up and once_down
    print(("PASS " if kept_ok else "FAIL ") + "...a kept server keeps its run's folder: it survives a later run while the server runs, and goes once the server is ended", (while_up, once_down))
    state_ok = state_ok and kept_ok
    ok = ok and state_ok
    with scratch.block() as td:
        kept = Path(td) / "nightly.json"
        none_yet = measured(kept)
        kept.write_text('{"ok": false, "secs": 2076.2}', encoding="utf-8")
        no_length = measured(kept)
        kept.write_text('{"ok": true, "secs": 2080.0, "suite_secs": 2076.2}', encoding="utf-8")
        length = measured(kept)
        kept.write_text("{not json", encoding="utf-8")
        torn = measured(kept)
    capped = none_yet is None and no_length is None and torn is None and length == 2076.2 and suite_cap(length) == 4152 and suite_cap(None) == SUITE_UNMEASURED
    print(("PASS " if capped else "FAIL ") + "the suite's cap: its measured length and as long again; a machine that measured none, a nightly that kept no length and a torn file: the unmeasured budget", (none_yet, no_length, torn, length, suite_cap(length)))
    ok = ok and capped
    with scratch.block() as td:
        was_kept, was_time = globals()["RUNS_KEPT"], time.strftime
        made = []
        try:
            globals()["RUNS_KEPT"] = 3
            for k in range(5):
                time.strftime = lambda *_a, k=k: "20261104-18000%d" % k
                res, srv = run_logs(td, "abcdef0123")
                res.write_text("x", encoding="utf-8")
                srv.write_text("y", encoding="utf-8")
                (Path(td) / (res.name.split(".")[0] + ".red") / "01-a-step").mkdir(parents=True)
                (Path(td) / (res.name.split(".")[0] + ".red") / "01-a-step" / "step.txt").write_text("z", encoding="utf-8")
                made.append(res.name)
        finally:
            globals()["RUNS_KEPT"], time.strftime = was_kept, was_time
        names = sorted(q.name for q in Path(td).iterdir())
        kept_ok = names == sorted(n for m in made[-3:] for n in (m, m.replace(".result.txt", ".server.log"), m.replace(".result.txt", ".red"))) and made[0] == "20261104-180000-abcdef0-%d.result.txt" % os.getpid()
        print(("PASS " if kept_ok else "FAIL ") + "EVERY RUN KEEPS ITS LOGS: a result, a server's log and its red steps' frames under one name, the moment first and its process last; the oldest swept past the runs kept, all together", names)
        import threading
        crowd = Path(td) / "crowd"
        crowd.mkdir()
        for k in range(300):
            for ext in ("result.txt", "server.log"):
                (crowd / ("20261101-%06d-abcdef0-1.%s" % (k, ext))).write_text("x" * 1000, encoding="utf-8")
        threw = []

        def sweeper():
            try:
                run_logs(crowd, "abcdef0123")
            except Exception as ex:
                threw.append("%s: %s" % (type(ex).__name__, str(ex)[:80]))
        try:
            globals()["RUNS_KEPT"] = 3
            crowd_ = [threading.Thread(target=sweeper) for _ in range(8)]
            for t_ in crowd_:
                t_.start()
            for t_ in crowd_:
                t_.join()
        finally:
            globals()["RUNS_KEPT"] = was_kept
        left_ = sorted({q.name.split(".")[0] for q in crowd.iterdir()})
        swept_ok = not threw and len(left_) == 2
        print(("PASS " if swept_ok else "FAIL ") + "...eight sweeps at once over 300 old runs: none refused, the two newest left (a sweep without its lock: a file another sweep was removing refused)", (threw[:2], left_))
        kept_ok = kept_ok and swept_ok
        # THE SWEEP TAKES ENDED RUNS ONLY: four old runs, the oldest's server's log held open by another process (a suite still running) -
        # the sweep returns, that run is left whole (its result, its log, its red steps), the next old one is gone, the two newest stay
        live = Path(td) / "live"
        live.mkdir()
        runs_ = ["20261102-00000%d-abcdef0-1" % k for k in range(4)]
        for r_ in runs_:
            (live / (r_ + ".result.txt")).write_text("x", encoding="utf-8")
            (live / (r_ + ".server.log")).write_text("y", encoding="utf-8")
            (live / (r_ + ".red") / "01-a-step").mkdir(parents=True)
            (live / (r_ + ".red") / "01-a-step" / "step.txt").write_text("z", encoding="utf-8")
        holder = subprocess.Popen([sys.executable, "-c", "import sys\nf = open(sys.argv[1], 'rb')\nprint('held', flush=True)\nsys.stdin.read()", str(live / (runs_[0] + ".server.log"))],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            holder.stdout.readline()
            globals()["RUNS_KEPT"] = 3
            try:
                run_logs(live, "abcdef0123")
                raised = None
            except Exception as ex:
                raised = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        finally:
            globals()["RUNS_KEPT"] = was_kept
            holder.stdin.close()
            holder.wait()
        left_live = sorted(q.relative_to(live).as_posix() for q in live.rglob("*"))
        whole = [r_ + x_ for r_ in (runs_[0], runs_[2], runs_[3]) for x_ in (".red", ".red/01-a-step", ".red/01-a-step/step.txt", ".result.txt", ".server.log")]
        ended_ok = raised is None and left_live == sorted(whole)
        print(("PASS " if ended_ok else "FAIL ") + "THE SWEEP TAKES ENDED RUNS ONLY: an old run whose server's log another process holds open is left whole and the sweep returns; the other old run is gone, the newest stay", (raised, left_live))
        kept_ok = kept_ok and ended_ok
        import gzip
        import ring
        st_, b_, base = Path(td) / "state", "suiterig", 1_800_000_000_000
        for d_ in (-10000, -6000, -3000, -500, 5000):
            ring.write(b_, gzip.compress(json.dumps({"t": base + d_, "text": {"stockTk": "at %d" % d_}, "scroll": [{"el": "stockRoom", "top": 3545, "height": 3827, "client": 282, "box": [700, 982]}],
                                                  "blocks": [{"tk": "XLU", "box": [1100, 1394]}]}).encode()), page="p1", now_ms=base + d_, state=st_, hours=4)   # a ring of the rig's own making names its hours
        x_ = {"ok": False, "name": "a step: that failed", "note": "what it computed", "secs": 3.6, "began": base - 4000, "at": base - 400, "browser": b_}
        got_ = keep_red(x_, 1, st_, Path(td) / "run.red", now_ms=base)
        d_ = Path(td) / "run.red" / "01-a-step-that-failed"
        names_ = sorted(q.name for q in d_.glob("*.json.gz"))
        said_ = (d_ / "frames.txt").read_text(encoding="utf-8") if (d_ / "frames.txt").exists() else ""
        step_ = (d_ / "step.txt").read_text(encoding="utf-8") if (d_ / "step.txt").exists() else ""
        want_ = ["%d-p1.json.gz" % (base + t) for t in (-6000, -3000, -500)]
        red_ok = names_ == want_ and got_ == want_ and "stockRoom at 3545 of 3827 (282 shown)" in said_ and "XLU 1100-1394" in said_ and "the page as the span began" in said_ and "what it computed" in step_ and "3 frames kept" in step_
        print(("PASS " if red_ok else "FAIL ") + "A RED STEP KEEPS WHAT IT SAW: of the page's frames, those from the step's start through the red and the one the page stood on as it began are copied beside the run's logs, "
              "each summarised with where the page stood in what scrolls and the stack's blocks as laid, and the step's note beside them", (names_, got_, said_[-300:], step_[:200]))
        kept_ok = kept_ok and red_ok
        ok = ok and kept_ok
        qf = Path(td) / "known.txt"
        qf.write_text("# a comment\na step | the serving implementer | 2026-11-19 | its mechanism\nan old step | someone | 2026-11-01 | long ago\n", encoding="utf-8")
        held = quarantine(qf, "2026-11-05")
        in_force = len(held) == 1 and held[0] == {"step": "a step", "owner": "the serving implementer", "until": "2026-11-19", "why": "its mechanism"} and is_known("a step and more", held) and not is_known("an old step", held)
        print(("PASS " if in_force else "FAIL ") + "the quarantine: a step in force is known by its beginning, one past its date fails as any other", held)
        last = quarantine(qf, "2026-11-19"), quarantine(qf, "2026-11-20")
        print(("PASS " if len(last[0]) == 1 and not last[1] else "FAIL ") + "...it stands through its date and not a day after", last)
        refused = []
        for bad in ("a step", "a step | no date | its mechanism", "a step | someone | soon | its mechanism", "a step |  | 2026-11-19 | its mechanism"):
            qf.write_text(bad + "\n", encoding="utf-8")
            try:
                quarantine(qf, "2026-11-05")
                refused.append(False)
            except ValueError:
                refused.append(True)
        print(("PASS " if all(refused) else "FAIL ") + "...a line with no owner, date or mechanism is refused", refused)
        one = [{"step": "x", "owner": "o", "until": "2026-11-19", "why": "w"}]
        warm_red = [("the S&P beta ranking", "HTTP 500: RuntimeError: no reason for BE@2018-07-25")]
        said_ = (verdict({"passed": 3, "total": 3}, [], [], []), verdict({"passed": 2, "total": 3}, [], one, []), verdict({"passed": 3, "total": 3}, [], one, []), verdict({"passed": 1, "total": 3}, ["f"], one, []),
                 verdict({"passed": 3, "total": 3}, [], [], warm_red))
        oks_, lines_ = [o_ for o_, _l in said_], [l_ for _o, l_ in said_]
        worded = (oks_ == [True, True, True, False, False] and lines_[0].endswith("· ALL PASS") and "ALL PASS" not in lines_[1] and "1 IN QUARANTINE" in lines_[1] and "1 quarantined" in lines_[1] and "ALL PASS" not in lines_[2] and "1 IN QUARANTINE" in lines_[2] and "PASS," not in lines_[3] and lines_[3].endswith("1 new failures")
                  and "PASS," not in lines_[4] and "ALL PASS" not in lines_[4] and lines_[4].endswith("the warm-up's asks that answered an error: the S&P beta ranking"))
        print(("PASS " if worded else "FAIL ") + "THE RUN'S VERDICT, ITS EXIT AND ITS LINE FROM ONE FUNCTION: ok with nothing failed (a step in quarantine alone stays ok), not ok with a failed step or a warm-up ask that answered an error, which the line names; the line says ALL PASS only when ok with nothing in quarantine", list(zip(oks_, lines_)))
        real = quarantine()
        print(("PASS " if all(q["owner"] and q["why"] for q in real) else "FAIL ") + "the list as it stands reads: %d in quarantine" % len(real))
        machine = Path(scratch.folder("orchard-suite-words-"))
        of_it = dict(os.environ, **{"ORCHARD_" + d.upper(): str(machine / d) for d in ("local", "state", "computer", "data")})   # a run it did not refuse would stand on this, and leave its log there
        worded_all = True
        for words in (["--help"], ["--only", "a step"], [], ["--run", "--prot", "1"]):
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), *words], capture_output=True, text=True, timeout=120, env=of_it)
            made_ = [p_.name for p_ in machine.rglob("*") if p_.is_file()]
            good = r.returncode == 2 and not r.stdout and "refused, nothing started" in r.stderr and "--run [--port N] [--only X]" in r.stderr and not made_
            worded_all &= good
            print(("PASS " if good else "FAIL ") + "asked %s the suite refuses, says the words it knows, and starts nothing" % (" ".join(words) or "nothing") + ("" if good else "  %s" % ((r.returncode, r.stdout[-300:], r.stderr[-300:], made_),)))
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        at_ = taken.getsockname()[1]
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--run", "--port", str(at_), "--only", "a step || another", "--timeout", "60", "--keep"], capture_output=True, text=True, timeout=120, env=of_it)
        taken.close()
        reached = r.returncode == 1 and "FAIL port %d is held by" % at_ in r.stdout and not r.stderr
        print(("PASS " if reached else "FAIL ") + "...and the gate's own words reach the run: asked a port another holds, with every option, it says so and starts nothing" + ("" if reached else "  %s" % ((r.returncode, r.stdout[-300:], r.stderr[-300:]),)))
        ok = ok and in_force and len(last[0]) == 1 and not last[1] and all(refused) and worded and worded_all and reached
    print("RESULT:", "ALL PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    _mode, _opt = modes.asked(sys.argv[1:], MODES, "app/suite.py")
    if _mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    sys.exit(0 if run(**{k[2:]: v for k, v in _opt.items()}) else 1)
