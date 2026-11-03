# -*- coding: utf-8 -*-
"""THE UI SUITE, HEADLESS (2026-09-26, environments: dev/staging on the laptop, production on the trader machine, the
suite in the gate): a VERIFY instance of the app server on a spare port - its own state, the sim standing in for every IBKR book,
no data worker - and Playwright's Chromium at 1600 x 1000 on /?selftest=1 (app/selftest.js drives the real controls). The suite's
own record is read back: one line per step, the exit code the verdict.

  python app/suite.py                      the laptop's check before a push (state under .local/verify, the machine's price data)
  python app/suite.py --port 8805          the gate's run on the trader machine, on the gate's own port (the supervisor sets ORCHARD_LOCAL
                                           to the live data and ORCHARD_STATE to the worktree's own; the minute store locks its writes across
                                           processes)
THE SUITE TESTS ONLY THE SERVER IT STARTS (2026-10-02, after a red gate): it refuses to run when its port (or the compute children's,
the ports after it) already answers - a server already there would answer the readiness check in its place and then be killed by the new
one's start (serve._free_port), the page landing in the gap; worse, a page served by it would test other code. Run: python app/suite.py
--selftest
THE SUITE STANDS ON THE FROZEN WORLD (2026-10-31): its server is a proving instance (app/proving.py) - the machine's data as of the
end of the world's last candle, every read cut there, nothing asked of the archive or a feed, its kept derivations in the proving home -
and the page's clock is installed at that moment, running from there. Nothing it reads changes under it and nothing of the live
server's is held: it waits for nothing, warms nothing from the feed, and runs beside a live session.
THE STANDING PROVING SERVER (2026-10-31): --standing runs the steps on the server the supervisor keeps warm (app/proving.py PORT: the dev
checkout's code on the frozen world) - its throwaway state written afresh, and only once it runs the checkout's code as it stands at the
moment as it is now - so a step alone takes its own seconds, not a server's start and warm-up.
  options: --port N (default 8795; the server's compute children take the ports after it, one each)  --keep (leave the server up afterwards)  --standing
           --only "<a>||<b>" (the steps whose name holds any of the parts)
           --timeout S (the suite's budget, default its cap: suite_cap)
THE SUITE'S CAP IS ITS MEASURED LENGTH AND AS LONG AGAIN (2026-11-04, the gate judged by its own clock): the budget was a number typed by hand, 2400 s
against a whole suite measured at 1253 s on a quiet night and 2076 s on a busy one, and the gate's own limit sat above it where it could never fire. A
cap only says a run has hung: it is what the last whole suite this machine finished took (the supervisor's nightly run keeps that length) and as long
again, so a machine busy with other work never reddens a run that is still landing its steps.

KNOWN FAILURES: app/suite_known.txt lists steps that fail today (a line = a step's name or its beginning). They are printed as KNOWN and
do not fail the run; a step outside the list that fails does. The list shrinks as they are fixed and must never grow silently: a new
failure is a red gate.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))   # THE one hop: app -> library (the key step and the warm-up both import from it)
KNOWN = HERE / "suite_known.txt"
SUITE_UNMEASURED = 3600                                  # seconds: the budget of a machine whose nightly has not finished a whole suite yet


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


def known_prefixes():
    if not KNOWN.exists():
        return []
    return [ln.strip() for ln in KNOWN.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def is_known(name, prefixes):
    return any(name.startswith(p) for p in prefixes)


def port_taken(port):
    """Whether anything answers on the port (127.0.0.1)."""
    import socket
    s = socket.socket()
    s.settimeout(1.0)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def busy_ports(port):
    """The suite's ports already in use: the server's and its compute children's (serve.CHILDREN: N+1 on, one each)."""
    import serve
    return [p for p in range(port, port + 1 + len(serve.CHILDREN)) if port_taken(p)]


def wait_up(port, secs=180):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/datastatus" % port, timeout=5).read()
            return True
        except Exception:
            time.sleep(1.0)
    return False




def standing_ready(port, log=print, secs=300):
    """The standing proving server, once it runs the checkout's code as it stands (proving.code_stamp) at the moment as it is now: its
    moment (epoch ms), or None past `secs` (said)."""
    import proving
    want_code, want_now = proving.code_stamp(ROOT), proving.moment()
    t0, said = time.time(), None
    while time.time() - t0 < secs:
        try:
            got = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/proving" % port, timeout=10).read())
        except Exception as ex:
            got = {"error": str(ex)[:120]}
        if got.get("code") == want_code and got.get("now") == want_now:
            return want_now
        line = "waiting for the standing server: %s" % (got.get("error") or "it runs code %s (the checkout's %s) at %s (the moment %s)" % (got.get("code"), want_code, got.get("now"), want_now))
        if line != said:
            log(line)
            said = line
        time.sleep(3)
    log("FAIL the standing server did not come to the checkout's code at the moment in %d s - is the supervisor keeping it (%s)?" % (secs, said))
    return None


def run(port=8795, keep=False, timeout=None, log=print, only=None, standing=False):
    import proving
    import paths
    if timeout is None:
        timeout = suite_cap(measured())
    if standing:                                                 # THE STANDING PROVING SERVER: its state written afresh, then the steps on it once it runs this code at this moment
        port = proving.PORT
        proving.prepare(proving.STANDING, ROOT)
        now_ms = standing_ready(port, log)
        if now_ms is None:
            return False
        srv, slog = None, None
    else:
        busy = busy_ports(port)
        if busy:
            log("FAIL port %s already answers - the suite tests only the server it starts: stop what holds it or give another --port" % ", ".join(map(str, busy)))
            return False
        env = proving.env()                                      # THE FROZEN WORLD: the server a proving instance - nothing to hold, nothing to warm from the feed
        proving.link_shared(log)
        now_ms = int(env["ORCHARD_NOW"])
        env.update(proving.prepare(Path(env.get("ORCHARD_STATE") or paths.verify_state(ROOT)), ROOT))   # its throwaway state (proving.prepare): a test's save or book never reaches the machine's
        env["PYTHONIOENCODING"] = "utf-8"
        slog = open(Path(env["ORCHARD_STATE"]) / "suite-server.log", "ab")
        srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(port), "--verify", "--no-reload"], cwd=str(HERE), env=env, stdout=slog, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    log("the suite's cap: %d s" % timeout)
    log("the frozen world: the machine's data as of %s (the end of the world's last candle)%s" % (time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now_ms / 1000)), " - the standing server" if standing else ""))
    fails = []
    known = known_prefixes()
    try:
        if srv is not None and not wait_up(port):
            log("FAIL the verify server did not answer on port %d (see %s)" % (port, slog.name))
            return False
        proving.warm(port, log)                                   # the world steps' reads, asked before any timed step (2026-10-24)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            ctx = b.new_context(viewport={"width": 1600, "height": 1000}, color_scheme="dark")
            ctx.add_init_script("(() => { const off = %d - Date.now(), RD = Date; class FrozenDate extends RD { constructor(...a) { if (a.length) { super(...a); } else { super(RD.now() + off); } } static now() { return RD.now() + off; } } globalThis.Date = FrozenDate; })();" % now_ms)   # THE PAGE'S CLOCK AT THE FROZEN MOMENT, running from there (the server's stands still: no slot ends within a run's minutes after a candle's end) - the date alone moves: the timers and the browser's performance timings stay real (Playwright's clock fakes them too: zero-delay polls batched, resource timings gone)
            pg = ctx.new_page()   # THE SUITE TESTS THE DARK SCENE (2026-10-25): the page follows the system's colour scheme and Playwright's default is light; the steps read the scene the app was built in, and the colour-scheme step puts the light one on by itself
            from urllib.parse import quote
            pg.goto("http://127.0.0.1:%d/index.html?selftest=1&v=%d%s" % (port, int(time.time()), "&only=" + quote(only) if only else ""), wait_until="domcontentloaded", timeout=120000)   # --only <text>: the steps whose name holds it
            t0 = time.time()
            seen = 0
            result = None
            while time.time() - t0 < timeout:
                time.sleep(3.0)
                try:
                    rec = pg.evaluate("() => ({log: (window.__selftestLog || []), res: window._selftest || null, wire: (window.__wireFails || [])})")
                except Exception as ex:
                    log("FAIL the page went away: %s" % str(ex)[:120])
                    return False
                for x in rec["log"][seen:]:
                    secs = (" · %.1fs" % x["secs"]) if x.get("secs") is not None else ""   # the step's seconds: where a run's time went
                    if x.get("ok"):
                        log("PASS " + x["name"] + secs)
                    elif is_known(x["name"], known):
                        log("KNOWN " + x["name"] + (" - " + x.get("note", "")[:140] if x.get("note") else "") + secs)
                    else:
                        log("FAIL " + x["name"] + (" - " + x.get("note", "") if x.get("note") else "") + secs)   # the note in full: a failure's evidence is never cut
                        fails.append(x["name"])
                seen = len(rec["log"])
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
        log("RESULT: %d/%d passed · %d known failures · %d new failures%s" % (result["passed"], result["total"], (result["total"] - result["passed"]) - len(fails), len(fails), " · ALL PASS" if not fails else ""))
        return not fails
    finally:
        if srv is not None and not keep:
            try:
                srv.terminate()
                srv.wait(timeout=15)
            except Exception:
                try:
                    srv.kill()
                except Exception:
                    pass
        if slog is not None:
            slog.close()


def _selftest():
    """A port held by another listener: the suite refuses before starting anything (no warm-up, no server); a free port is free."""
    import socket
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(16)                                       # room for every probe (a backlog of one is filled by the first)
    p = held.getsockname()[1]
    lines = []
    try:
        refused = run(port=p, log=lines.append) is False and len(lines) == 1 and lines[0].startswith("FAIL port %d" % p)
        taken = port_taken(p)
    finally:
        held.close()
    free = not port_taken(p)
    ok = refused and taken and free
    print(("PASS " if ok else "FAIL ") + "a port another listener holds: the suite refuses before starting anything, naming the port; once released it is free", lines)
    with tempfile.TemporaryDirectory() as td:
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
    print("RESULT:", "ALL PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    a = sys.argv
    if "--selftest" in a:
        sys.exit(0 if _selftest() else 1)
    port = int(a[a.index("--port") + 1]) if "--port" in a else 8795
    tmo = int(a[a.index("--timeout") + 1]) if "--timeout" in a else None
    only = a[a.index("--only") + 1] if "--only" in a else None
    sys.exit(0 if run(port=port, keep="--keep" in a, timeout=tmo, only=only, standing="--standing" in a) else 1)
