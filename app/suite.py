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
N+1 .. N+3) already answers - a server already there would answer the readiness check in its place and then be killed by the new
one's start (serve._free_port), the page landing in the gap; worse, a page served by it would test other code. Run: python app/suite.py
--selftest
Before the browser, the runner WARMS the minute months of the names the suite's chart is likely to pick (the largest full-history
names and SPY, the last seven months): a cold multi-month fetch inside a 30-second step was a red gate on a fresh machine.
  options: --port N (default 8795; the server's compute children take N+1 .. N+3)  --keep (leave the server up afterwards)
           --timeout S (the suite's budget, default 2400 - the one long step, every gesture at every size, is ~630 s of its own client waits; the gate's colder server took the whole run past the old 1500 on 2026-10-13)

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
    """The suite's ports already in use: the server's and its compute children's (N+1 .. N+3: derive, world, engine)."""
    return [p for p in (port, port + 1, port + 2, port + 3) if port_taken(p)]


def wait_up(port, secs=180):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/datastatus" % port, timeout=5).read()
            return True
        except Exception:
            time.sleep(1.0)
    return False


WARM = ("SPY", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "BRK-B", "SPHB")


def warm(log=print):
    """The minute months the suite's intraday steps will need, asked into the shared candle archive now rather than inside a timed step."""
    import datetime as dt
    import candles as _cndl
    import exchange_time as XT
    import dataset_query as dq
    end = dt.date.today(); start = end - dt.timedelta(days=210)
    t0 = time.time()
    for tk in WARM:
        try:
            n = len(_cndl.rows(dq.holder_of(tk), "1m", *XT.stretch(_cndl._cal(), start.isoformat(), end.isoformat()))["start"])   # the security each ticker names today
            log("warm %s: %d minute bars" % (tk, n))
        except Exception as ex:
            log("warm %s: %s" % (tk, str(ex)[:100]))
    log("warm: %.0f s" % (time.time() - t0))


def warm_server(port, log=print):
    """What the world steps read, asked of the test server before the page opens (2026-10-24): the world set's dollar volume and return
    at the last kept day's close (the page's cursor on a kept day is its 1-day slot's end, the session's close - not the candle's end at
    midnight: the ask must carry the step's own `b` or the server's cache never serves the step), its tree over the clustering window,
    the S&P beta ranking and derive at the ranked-baskets step's cursor (the close 60 kept days back). Each ask lands in the server's own memory (the facts tables) or on disk (the tree), where the steps find it;
    a failure is logged, never fatal - the step will say so itself."""
    import urllib.request
    import urllib.parse
    import dataset_query as dq
    import exchange_time as XT
    mx = dq._load()["matrix"]
    ends = mx["ends"]
    _pre, _op, cl, post = XT.day_parts(XT.Calendar.xnys())
    day_of = {int(p_) // 1_000_000: k for k, p_ in enumerate(post)}             # a kept day by its candle's end (midnight after it)
    at_close = lambda e: int(cl[day_of[int(e) // 1_000_000]]) // 1_000_000     # THE STEP'S MOMENT: the page's day cursor is the 1-day slot's end, the session's close (16:00 New York) - the warm asks there, or the server's cache (keyed on b) never serves the step
    b_last, b_rank = at_close(ends[-1]), at_close(ends[-60])
    asks = [("the world's dollar volume", "/derive?name=dollarvol&set=world&b=%d&win=-21&res=1D" % b_last),
            ("the world's return", "/derive?name=return&set=world&b=%d&win=-21&res=1D" % b_last),
            ("the world's tree", "/world?set=world&win=126&res=1D&b=%d" % b_last),
            ("the world's territory scores", "/gderive?name=dollarvol&kind=tree&swin=-126&sres=1D&sb=%d&b=%d&win=-21&set=world&res=1D" % (b_last, b_last)),   # the tiling of the tree's boxes (a warm treemap step IS the territory scores): the world-universe step read it cold - 125, 170, 181 s in three gates against a 180 s budget (2026-10-27)
            ("the S&P beta ranking", "/ranking?set=sp500&as_of=%d&measure=beta&window=21&res=1D" % b_rank),
            ("the S&P beta derive", "/derive?name=beta&set=sp500&b=%d&win=-21&res=1D" % b_rank)]
    t0 = time.time()
    for what, path in asks:
        t1 = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s&job=warm-%s" % (port, path, urllib.parse.quote(what)), timeout=900) as r:
                n = len(r.read())
            log("warm %s: %d B in %.0f s" % (what, n, time.time() - t1))
        except Exception as ex:
            log("warm %s: %s" % (what, str(ex)[:120]))
    log("warm the server: %.0f s" % (time.time() - t0))


def polygon_key_from_live(log=print):
    """A worktree has no .env: the key lives beside the live checkout, the parent of the shared ORCHARD_LOCAL. Set into this process's
    environment (never logged) so the warm-up and the verify server inherit it; nothing to do when the environment already has it."""
    if os.environ.get("POLYGON_API_KEY") or (ROOT / ".env").exists():
        return
    import polygon_fetch as pf
    k = pf.key_in(Path(os.environ["ORCHARD_LOCAL"]).parent / ".env") if os.environ.get("ORCHARD_LOCAL") else None
    if k:
        os.environ["POLYGON_API_KEY"] = k; log("polygon key: from the live checkout"); return
    log("polygon key: none in the environment, no .env here or beside the live data - minute fetches will fail")


def live_hold(port, secs, log=print):
    """A SUITE ON THE LIVE MACHINE'S DATA HOLDS THE LIVE SERVER'S DATA WORK (2026-10-28, the market-lock night: a hand-run suite after the
    close read the whole-market store while the live server's refresh was bringing it up - a backtest, the live sync and two steps
    died waiting on one lock). The gate already takes this hold; a suite run by hand beside a live server now takes the same one
    (POST /hold?by=suite), waits until no pass is under way, and releases it when it ends. Returns the holder to release, or None: no
    live server beside this run, or its data work already held by another (the gate's run - its hold covers this one, and a release
    here would end it)."""
    import supervisor as sup
    if int(port) == sup.SERVER_PORT or not sup.port_answers(sup.SERVER_PORT):
        return None
    import urllib.request
    try:
        st = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/datastatus" % sup.SERVER_PORT, timeout=30).read()).get("hold") or {}
    except Exception as ex:
        log("the live server's hold could not be read (%s): this run does not hold its data work" % str(ex)[:80])
        return None
    if st.get("held") and st.get("by") not in ("", "suite"):
        log("the live server's data work is held by '%s' already: this run is covered by that hold" % st.get("by"))
        return None
    live = sup.LiveServer(sup.SERVER_PORT, lambda: True)
    w = sup.quiet_wait(lambda: live.hold("suite", secs), 900)
    if w is None:
        log("the live server's data work did not go quiet in 900 s: this run goes on beside it (its hold stays, released at the end)")
    else:
        log("the live server's data work held for this run (quiet after %.0f s)" % w)
    return live


def run(port=8795, keep=False, timeout=2400, log=print, only=None):
    busy = busy_ports(port)
    if busy:
        log("FAIL port %s already answers - the suite tests only the server it starts: stop what holds it or give another --port" % ", ".join(map(str, busy)))
        return False
    polygon_key_from_live(log)
    env = dict(os.environ)
    held = live_hold(port, timeout + 900, log)                   # before the warm-up: it reads the shared data too
    warm(log)
    import paths
    env.setdefault("ORCHARD_STATE", str(paths.verify_state(ROOT)))
    env["PYTHONIOENCODING"] = "utf-8"
    Path(env["ORCHARD_STATE"]).mkdir(parents=True, exist_ok=True)
    strat = Path(env["ORCHARD_STATE"]) / "strategies.json"   # THE TEST SERVER'S OWN SAVED STRATEGIES (2026-10-16): a throwaway copy of the machine's list - a test save never reaches it
    strat.write_text(paths.STRATEGIES.read_text(encoding="utf-8") if paths.STRATEGIES.exists() else "{}\n", encoding="utf-8")
    env["ORCHARD_STRATEGIES"] = str(strat)
    mixes = Path(env["ORCHARD_STATE"]) / "mixes.json"            # THE TEST SERVER'S OWN SAVED MIXES (2026-10-24): the same throwaway rule
    mixes.write_text(paths.MIXES.read_text(encoding="utf-8") if paths.MIXES.exists() else "{}\n", encoding="utf-8")
    env["ORCHARD_MIXES"] = str(mixes)
    bdefs = Path(env["ORCHARD_STATE"]) / "books_defs"            # THE TEST SERVER'S OWN BOOKS (2026-10-25): a throwaway copy of the repo's books/*.json - a book made from the pane in a test never reaches git
    bdefs.mkdir(parents=True, exist_ok=True)
    for f in bdefs.glob("*.json"):
        f.unlink()
    for f in (ROOT / "books").glob("*.json"):
        (bdefs / f.name).write_bytes(f.read_bytes())
    env["ORCHARD_BOOKS"] = str(bdefs)
    env["ORCHARD_RING"] = str(Path(env["ORCHARD_STATE"]) / "ring_machine")   # THE TEST SERVER'S OWN MACHINE RING (2026-10-28): its video never reaches the machine's ring
    slog = open(Path(env["ORCHARD_STATE"]) / "suite-server.log", "ab")
    srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(port), "--verify", "--no-reload"], cwd=str(HERE), env=env, stdout=slog, stderr=subprocess.STDOUT,
                           creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    fails = []
    known = known_prefixes()
    try:
        if not wait_up(port):
            log("FAIL the verify server did not answer on port %d (see %s)" % (port, slog.name))
            return False
        warm_server(port, log)                                   # the world steps' reads, asked before any timed step (2026-10-24)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            pg = b.new_context(viewport={"width": 1600, "height": 1000}, color_scheme="dark").new_page()   # THE SUITE TESTS THE DARK SCENE (2026-10-25): the page follows the system's colour scheme and Playwright's default is light; the steps read the scene the app was built in, and the colour-scheme step puts the light one on by itself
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
        if not keep:
            try:
                srv.terminate()
                srv.wait(timeout=15)
            except Exception:
                try:
                    srv.kill()
                except Exception:
                    pass
        slog.close()
        if held is not None:
            try:
                held.release("suite")
                log("the live server's data work released")
            except Exception as ex:
                log("the live server's hold could not be released (%s) - it lapses at its deadline" % str(ex)[:80])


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
    print("RESULT:", "ALL PASS" if ok else "1 FAIL")
    return ok


if __name__ == "__main__":
    a = sys.argv
    if "--selftest" in a:
        sys.exit(0 if _selftest() else 1)
    port = int(a[a.index("--port") + 1]) if "--port" in a else 8795
    tmo = int(a[a.index("--timeout") + 1]) if "--timeout" in a else 2400
    only = a[a.index("--only") + 1] if "--only" in a else None
    sys.exit(0 if run(port=port, keep="--keep" in a, timeout=tmo, only=only) else 1)
