# -*- coding: utf-8 -*-
"""A LANDING THE USER NEVER NOTICES (2026-11-05: the app cannot switch to new code until that code answers as
fast as the old). What it is in the world: the code answering the user is a version, and a version is fit to answer once it has answered
everything the user can load; until then the one before it keeps answering. Port 8770 belongs to whichever version is fit.

  the warm      in the commit's own folder, on its own ports: what the user can load asked through the server's own door - the menus and each page's
                newest open, no ask that carries a strategy (a strategy's run is made when the user asks it; a landing makes none) - one pass, every ask
                as the user makes it and as many at once as the release has workers: it
                stands unless the new code refuses what the old one answers (a refusal the old version also gives is an answer; the old
                one is asked only where the new one refused). How long an ask took is its own [ask] line's, and holds nothing. A version
                that refuses what the old one answers stays out
  the hand-over the listening socket shared with the new server (a port with no gap and no hop); the old one stops accepting, closes its
                kept connections, finishes the asks in flight and exits
  the watch     --watch: the proof of a real landing. It reaches only the user's port, so it cannot warm the version it measures; each
                thing a landing holds, its first ask after the switch counts; each reply names the code that made it

  python app/landing.py --warm <port> <the old version's port>    the last line is the verdict, as json
  python app/landing.py --watch <the user's port> <out.jsonl>     until the code answering has moved and every saved thing has been read once
  python app/landing.py --selftest                                the rig: the verdicts on hand asks, and two real servers handing over a port
"""
import concurrent.futures
import dataclasses
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths  # noqa: E402                            # the one ask of a landing door (paths.ask_landing)

ASK_STANDARD_S = 3.0                               # THE STANDARD (2026-11-04): any operation answers within about this
WORKERS = os.cpu_count() or 1                      # HOW MANY AT ONCE, ONE WORD: the pass's asks, as many as a release's compute processes (serve.py's _Pool, capped at the machine's logical cores)
SAID = ("asks", "secs", "refused_once", "refused_by_both")   # what a warm's verdict says beyond ready and why: the landing's line and its release notes read these
REPLAY_S = 120                                     # what the old version answered in the last hour, asked of the new one: never a condition, a bound


# ---- what the user can load ------------------------------------------------------------------------------------------------------
def carries_a_strategy(path):
    """Does an ask carry a strategy: a /backtest, a /book, or an /indicators whose `ind` names a rule (a rule chip is spelled `rule:`)? What the user asks of
    a strategy is the run it makes, and that run is the user's ask to make, never a landing's or a probe's."""
    parts = urllib.parse.urlsplit(path)
    if parts.path in ("/backtest", "/book"):
        return True
    return parts.path == "/indicators" and any("rule:" in v for v in urllib.parse.parse_qs(parts.query).get("ind", []))


def what_the_user_can_load():
    """[(kind, name, path)]: what must be held before a switch and what the probe asks - the three menus (what each subject takes, the saved strategies, the saved
    mixes) and each page's newest open, asked as the page asks them, less every ask that carries a strategy (carries_a_strategy: no saved strategy, no mix, no
    page open that is one). A strategy's run is a derivation, made when something asks it; a landing and a probe are not that asker."""
    out = [("menu", "what each subject takes", "/vocab?subjects=1"), ("menu", "the saved strategies", "/saved"), ("menu", "the saved mixes", "/mixes")]
    return out + newest_page_opens()


def newest_page_opens():
    """[("open", whose, path)]: what each browser's newest page open asked to show the view it restored (serve's opens.json; 2026-11-07: a
    release is not fit until it answers those within the standard too) - asked as the user asked them, less those that carry a strategy."""
    import fileio
    import paths
    try:
        opens = fileio.read_json(paths.STATE / "opens.json")
    except FileNotFoundError:                          # no page has opened here yet: nothing to ask; a file that cannot be read is an error, and travels up
        return []
    return [("open", "%s's page open" % browser, path) for browser, o in sorted(opens.items()) for path in o.get("asks", []) if not carries_a_strategy(path)]


def answering_port(old_port):
    """The port of the version answering the user: the one the supervisor names, else the old version's."""
    return int(os.environ.get("ORCHARD_ANSWERING_PORT") or old_port)


# ---- the asks --------------------------------------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Reply:
    """WHAT AN ASK GOT, ONE NAMED THING: read by its names, never by position. It cannot be unpacked or indexed, so a reader of another
    shape fails in every rig that reaches it, and a field added later breaks no reader. A reply with an error status is an answer; no
    reply is status 0. Every rig's hand-made answer is one of these, so no rig hands a shape the real ask does not have."""
    secs: float                                    # the clock's seconds of the ask
    status: int                                    # the reply's status; 0: no reply came
    code: str | None = None                        # the commit the reply names (X-Orchard-Code)
    made: str | None = None                        # how many runs its process has made whole (X-Orchard-Made)
    refused: int = 0                               # the parts of the reply it refuses: said.refusals over its own bytes, as the page reads them


def ask(port, path, timeout=None):
    """One ask through a server's own door, as the machine's: -> Reply."""
    import said
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers={"X-Orchard-Machine": "1"})   # the machine's own ask: never counted as the user's, said so in its [ask] line
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return Reply(secs=time.perf_counter() - t0, status=r.status, code=r.headers.get("X-Orchard-Code"), made=r.headers.get("X-Orchard-Made"),
                         refused=said.refusals(body, r.headers.get("Content-Type")))
    except urllib.error.HTTPError as e:
        e.read()
        return Reply(secs=time.perf_counter() - t0, status=e.code, code=e.headers.get("X-Orchard-Code"), made=e.headers.get("X-Orchard-Made"))
    except OSError:
        return Reply(secs=time.perf_counter() - t0, status=0)


def answered(got):
    """An ask answered: a reply, its status below 400, no part of it refused (a refusal inside a reply that answers the rest is the page's refusal at its pane)."""
    return 0 < got.status < 400 and not got.refused


def _as(got):
    """What a version said to an ask, in words."""
    if got.status == 0:
        return "gives no reply"
    if got.status >= 400 or not got.refused:
        return "answers %s" % got.status
    return "refuses %d part%s of its %s" % (got.refused, "" if got.refused == 1 else "s", got.status)


def a_pass(asks, new, old, workers=WORKERS, log=print):
    """THE PASS, HELD ONLY BY A REFUSAL: every thing the user can load asked of the new version as the user asks it, as many at once as the release has
    workers. new, old: path -> its Reply. What it is in the world: a version is fit once it answers what the one before it answers; how
    long an ask takes is that ask's own fact, in its [ask] line with its own work, and holds nothing. The old version is asked only where
    the new one refused, the ask unchanged, so it answers from what it keeps and makes nothing for the judgment. A refusal the old one
    gives too is an answer, and is said; where the old one answers, the new one is asked once more: answering then, the refusal followed
    the moment (another machine at that second, a making under way) and is said; refusing again, the new code refuses what the old one
    answers, and the pass does not stand. -> {stands, refused, refused_by_both, refused_once}."""
    def judged(item):
        kind, name, path = item
        got = new(path)
        if answered(got):
            return None
        was = old(path)
        if not answered(was):
            return "refused_by_both", "%s %r" % (kind, name)
        again = new(path)
        if answered(again):
            return "refused_once", "%s %r: the new code %s where the old one %s; asked again, it answered" % (kind, name, _as(got), _as(was))
        return "refused", "%s %r: the new code %s, and asked again %s, where the old one %s" % (kind, name, _as(got), _as(again), _as(was))
    out = {"refused": [], "refused_by_both": [], "refused_once": []}
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for said in pool.map(judged, asks):
            if said is not None:
                out[said[0]].append(said[1])
    return dict(out, stands=not out["refused"])


def replay(port, old_port, log=print):
    """What the version answering the user answered in the last hour, asked of the new one: the user's open view, read before it is asked - less every ask that carries a strategy
    (carries_a_strategy: its run is made when the user asks it, never by a landing). A bound, never a condition: anything else may stay a slower first read."""
    try:
        recent = [p for p in _landing(answering_port(old_port), "do=recent")["recent"] if not carries_a_strategy(p)]
    except (OSError, ValueError, KeyError) as ex:
        log("the old version's last hour could not be read: %s" % str(ex)[:120])
        return
    t0, done = time.time(), 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for got in pool.map(lambda p: None if time.time() - t0 > REPLAY_S else ask(port, p, timeout=REPLAY_S), recent):
            done += got is not None
    log("%d of the old version's %d asks of the last hour asked of the new one in %.0f s" % (done, len(recent), time.time() - t0))


def warm(port, old_port, log=print):
    """The whole warm: one pass, the last hour replayed once it stands. -> the verdict {ready, why, asks, secs, refused_once, refused_by_both}."""
    t0 = time.time()
    asks = what_the_user_can_load()
    t1 = time.time()
    p = a_pass(asks, lambda p_: ask(port, p_), lambda p_: ask(old_port, p_), log=log)
    log("the pass: %d asks in %.0f s, %d at once, %d refused, %d refused by the old version too, %d refused once" % (len(asks), time.time() - t1, WORKERS, len(p["refused"]), len(p["refused_by_both"]), len(p["refused_once"])))
    verdict = {"ready": p["stands"], "why": "; ".join(p["refused"][:6]), "asks": len(asks), "refused_once": p["refused_once"], "refused_by_both": p["refused_by_both"]}
    if verdict["ready"]:
        replay(port, old_port, log)
    verdict["secs"] = round(time.time() - t0, 1)
    return verdict


# ---- the hand-over: the supervisor's, on the two servers' own ports --------------------------------------------------------------
def _landing(port, what, body=b""):
    """The ask of a server's landing door: paths.ask_landing, the one definition (a POST, as serve.py answers it)."""
    return paths.ask_landing(port, what, body)


def hand_over(old_port, new_port, front):
    """The user's port, held by the new server from this moment; the old one still holds it until told to leave. A server that is gone gives nothing to share: the new one binds it. The socket is shared with the process the new server says it is (a virtual environment's python.exe is a launcher: the pid a parent holds is not the interpreter's)."""
    try:
        held = _landing(old_port, "do=share&pid=%d" % _landing(new_port, "do=pid")["pid"])
    except OSError:
        held = {"socket": ""}
    _landing(new_port, "do=take&port=%d" % front, held["socket"].encode("ascii"))
    for beside in held.get("beside", ()):              # every listener the old one holds beside it, the same way; a version that knows no such door takes none, and the listener ends with the old one
        try:
            _landing(new_port, "do=take-beside", beside.encode("ascii"))
        except OSError as ex:
            print("a listener beside the front port was not taken: %s" % ex, flush=True)
    _landing(new_port, "do=foreground")


def leave(old_port):
    """The old server stops accepting, closes its kept connections, finishes what is in flight and exits."""
    try:
        _landing(old_port, "do=leave")
    except OSError:
        pass                                           # gone already: nothing to leave


# ---- the proof of a real landing -------------------------------------------------------------------------------------------------
def watch(front, out, log=print):
    """Asks through the user's port only, one every second or so, naming what answered; when the code moves, every thing a landing holds (what_the_user_can_load: the menus and the page opens, no ask that carries a strategy) is read once, and the verdict is what those first reads took. It cannot warm the new version: until the switch nothing here reaches it."""
    asks = what_the_user_can_load()
    rows, seen = [], None
    n = 0

    def one(kind, name, path, first):
        nonlocal n
        n += 1
        got = ask(front, path)
        row = {"at": time.time(), "kind": kind, "name": name, "secs": round(got.secs, 2), "status": got.status, "code": got.code, "made": got.made, "refused": got.refused, "first": first}
        rows.append(row)
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        return row

    while True:
        kind, name, path = asks[n % len(asks)]
        row = one(kind, name, path, False)
        if row["code"] is not None:
            seen = seen or row["code"]
            if row["code"] != seen:
                break
        time.sleep(1.0)
    log("the code answering moved: %s -> %s, after %d asks, the slowest %.2f s, %d unanswered" % (seen[:12], row["code"][:12], len(rows), max(r["secs"] for r in rows), sum(1 for r in rows if r["status"] == 0)))
    firsts = [one(k_, nm, p, True) for k_, nm, p in asks]
    wrong = [r for r in firsts if r["code"] != row["code"]]
    over = [r for r in firsts if r["secs"] > ASK_STANDARD_S]
    lost = [r for r in rows if r["status"] == 0]
    verdict = {"asks": len(firsts), "slowest": max(r["secs"] for r in firsts), "over": [(r["kind"], r["name"], r["secs"]) for r in over], "wrong_code": len(wrong), "unanswered": len(lost), "refused": [(r["kind"], r["name"], r["status"], r["refused"]) for r in firsts if r["status"] >= 400 or r["refused"]]}
    log("first reads after the switch: " + json.dumps(verdict))
    return not over and not wrong and not lost


# ---- the rig ---------------------------------------------------------------------------------------------------------------------
def _class_of(pid):
    """Another process's priority class, read from the system."""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, 0, pid)                                     # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        return k.GetPriorityClass(h)
    finally:
        k.CloseHandle(h)


def _page_half(chk, until, folder, serve, set_releases, lives_of, free_ports, front, port_b, page_b, code_b, srv_b):
    """THE PAGE'S HALF (2026-11-10; core.js): real pages in a real browser, served by release B through the user's
    port, while B leaves the port for C (another version of the page). Each page names its version on its asks and its life; told to move,
    it opens its next life before it lets the first go (B never counts fewer than its pages); a page of the old version stays while the user can
    see it - its reads answered by B, its ring frames taken by C - and moves to C the moment its tab is hidden; a write from it is refused
    and it reloads at its first rest; a page whose release died reloads at its first rest. Hidden is told as the browser tells it (a
    headless tab is never hidden): the document's visibility and its visibilitychange."""
    import threading
    from playwright.sync_api import sync_playwright
    c_dir = folder("c")
    with open(c_dir / "app" / "index.html", "ab") as f_:
        f_.write(b"\n<!-- a third version of the page -->\n")
    os.utime(c_dir / "library" / "paths.py", (1_600_000_000, 1_600_000_000))       # and of the code
    port_c = free_ports(1)[0]
    srv_c = serve(c_dir, port_c)
    code_c, page_c = ask(port_c, "/ping").code, _landing(port_c, "do=page")["page"]
    both = {port_b: ("b", page_b), port_c: ("c", page_c)}
    set_releases(port_b, both)

    def rel(p):                                        # the page's release as it says it (None while it reloads)
        try:
            return p.evaluate("typeof pageRelease === 'function' ? pageRelease() : null")
        except Exception:
            return None

    def hide(p):
        p.evaluate("() => { for (const [k, v] of [['visibilityState', 'hidden'], ['hidden', true]]) { Object.defineProperty(document, k, { configurable: true, get: () => v }); } document.dispatchEvent(new Event('visibilitychange')); }")

    def marked(p):                                     # the document the rig marked is still the page's (no reload)
        try:
            return p.evaluate("window.__rigMark === 1")
        except Exception:
            return False

    def ev(p, js):                                     # what the page answers, or None when it reloaded under the ask
        try:
            return p.evaluate(js)
        except Exception:
            return None

    def watch_lives(p, log):                           # the page's lives as the browser's network sees them: a life's reply (open) and its end, in the order they happened
        p.on("response", lambda r: log.append(("open", r.request)) if "/life?" in r.url else None)
        p.on("requestfailed", lambda q: log.append(("end", q)) if "/life?" in q.url else None)
        p.on("requestfinished", lambda q: log.append(("end", q)) if "/life?" in q.url else None)

    with sync_playwright() as pw:
        br = pw.chromium.launch(headless=True)
        try:
            ctx = br.new_context()
            pages, logs = [], []
            for _ in range(3):
                p = ctx.new_page()
                logs.append([])
                watch_lives(p, logs[-1])
                p.goto("http://127.0.0.1:%d/index.html?v=1" % front, wait_until="load", timeout=60000)
                until(lambda: (rel(p) or {}).get("life") == 1 and (rel(p) or {}).get("current") == page_b, 20)
                p.evaluate("window.__rigMark = 1")
                pages.append(p)
            p1, p2, p3 = pages
            said = [rel(p) for p in pages]
            chk("THE PAGE'S HALF (2026-11-10, item 11): each page names the version it was served (its stamp), knows the current one from the replies, and holds one life, counted by its release",
                all(s and s["page"] == page_b and s["current"] == page_b and s["life"] == 1 and s["opened"] == 1 for s in said) and lives_of(port_b) == 3 and lives_of(port_c) == 0, (said, lives_of(port_b)))
            hide(p1)
            time.sleep(1.5)
            chk("...a hidden page of the current version stays", marked(p1) and (rel(p1) or {}).get("page") == page_b, rel(p1))
            p1.evaluate("() => { delete document.visibilityState; delete document.hidden; document.dispatchEvent(new Event('visibilitychange')); }")
            low, stop = [99], threading.Event()

            def sample():
                while not stop.is_set():
                    try:
                        low[0] = min(low[0], lives_of(port_b))
                    except OSError:
                        low[0] = -1
                    time.sleep(0.01)
            th = threading.Thread(target=sample, daemon=True)
            th.start()
            hand_over(port_b, port_c, front)
            set_releases(port_c, both)
            leave(port_b)
            moved = until(lambda: all((rel(p) or {}).get("opened") == 2 and (rel(p) or {}).get("life") == 1 for p in pages), 20)
            time.sleep(0.5)
            stop.set()
            th.join(5)

            def order(log):                            # the first life's end came after the second's reply
                firsts = [q for k, q in log if k == "open"]
                if len(firsts) != 2:
                    return "%d lives opened" % len(firsts)
                at = {(k, id(q)): i for i, (k, q) in enumerate(log)}
                end1, open2 = at.get(("end", id(firsts[0]))), at.get(("open", id(firsts[1])))
                return "ok" if end1 is not None and open2 is not None and open2 < end1 else "the first life ended at %s, the next opened at %s" % (end1, open2)
            orders = [order(g) for g in logs]
            chk("TOLD TO MOVE, A PAGE OPENS ITS NEXT LIFE THROUGH THE USER'S PORT BEFORE IT LETS THE FIRST GO (the browser's own record: the next life's reply, then the first's end): the old release never counts fewer lives than its open pages, and stays",
                moved and orders == ["ok"] * 3 and low[0] >= 3 and lives_of(port_b) == 3 and srv_b.poll() is None, (orders, [rel(p) for p in pages], low[0], lives_of(port_b), srv_b.poll()))
            st_, code_, cur_ = ev(p1, "() => fetch('/nosuch-page').then(r => [r.status, r.headers.get('X-Orchard-Code'), r.headers.get('X-Orchard-Page-Current')])") or (None, None, None)
            chk("A PAGE STAYS ON THE RELEASE THAT SERVED IT while the user can see it: its read is answered by the old code through the user's port (its version rides on the ask), the reply names the current page, the page stays",
                code_ == code_b and cur_ == page_c and marked(p1) and (rel(p1) or {}).get("current") == page_c, (st_, code_, cur_, rel(p1)))
            ring_ = ev(p1, "async () => { const gz = await new Response(new Blob(['{}']).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer(); const r = await fetch('/ring?browser=rig&page=p1', { method: 'POST', body: gz }); return [r.status, r.headers.get('X-Orchard-Code')]; }")
            time.sleep(1.0)
            chk("...what it says of itself (a ring frame) is taken by the release answering the user, and the page stays", ring_ == [200, code_c] and marked(p1), (ring_, rel(p1)))
            hide(p1)
            went = until(lambda: (rel(p1) or {}).get("page") == page_c and (rel(p1) or {}).get("life") == 1, 20)
            chk("THE MOVE: its tab hidden, the old version's page reloads into the current one and lives there; the old release counts the two pages left",
                went and not marked(p1) and until(lambda: lives_of(port_c) == 1 and lives_of(port_b) == 2, 10), (rel(p1), lives_of(port_c), lives_of(port_b)))
            p2.evaluate("() => { window.__wrote = fetch('/saved?do=list', { method: 'POST' }).then(r => r.status); return 1; }")
            went2 = until(lambda: (rel(p2) or {}).get("page") == page_c and (rel(p2) or {}).get("life") == 1, 20)
            chk("A WRITE FROM A PAGE THAT IS NOT THE CURRENT ONE is refused: the page reloads at its first rest, into the current one",
                went2 and not marked(p2) and until(lambda: lives_of(port_c) == 2 and lives_of(port_b) == 1, 10), (rel(p2), lives_of(port_c), lives_of(port_b)))
            srv_b.kill()
            went3 = until(lambda: (rel(p3) or {}).get("page") == page_c and (rel(p3) or {}).get("life") == 1, 30)
            chk("A PAGE WHOSE RELEASE DIED: its life refused, it reloads at its first rest into the current one, which counts every page",
                went3 and not marked(p3) and until(lambda: lives_of(port_c) == 3, 10), (rel(p3), lives_of(port_c)))
        finally:
            br.close()


def _another_address(chk, until, serve, a_dir, b_dir, td, free_ports, answers_at, net, procs_):
    """A LANDING WHOSE RELEASE IS GIVEN ANOTHER ADDRESS: started the way the supervisor starts a release (its environment holds what the machine's
    .env gives, settings.held; its folder holds no .env), it answers at that address on its own port; the front port, handed over at the old
    address, is let go and bound anew at the new one - never kept open where the setting no longer says. And the old way of binding every
    address ("") is the same address as APP_ADDRESS=0.0.0.0, so the first landing after APP_ADDRESS was named takes the port with no gap."""
    import socket
    import settings
    import threading
    s_ = socket.socket()
    s_.bind(("", 0))
    (td / "machine").mkdir(exist_ok=True)
    (td / "machine" / ".env").write_text("APP_ADDRESS=0.0.0.0\n", encoding="utf-8")
    given = settings.held(td / "machine" / ".env")                   # what Versions.machine_env hands a release
    os.environ["APP_ADDRESS"] = given["APP_ADDRESS"]
    try:
        chk("a port bound at every address the old way (\"\") is at APP_ADDRESS=0.0.0.0's address: the first landing after the setting is named shares the port", s_.getsockname()[0] == settings.get("APP_ADDRESS"), s_.getsockname())
    finally:
        os.environ.pop("APP_ADDRESS")
        s_.close()
    front, port_a, port_b = free_ports(3)
    srv_a = serve(a_dir, port_a, "--front", str(front), log_as="a2")
    srv_b = serve(b_dir, port_b, given=given, log_as="b2")
    code_a, code_b = ask(port_a, "/ping").code, ask(port_b, "/ping").code
    chk("A RELEASE STARTED FROM A FOLDER WITH NO .ENV ANSWERS AT THE ADDRESS ITS STARTER HANDED IT: given APP_ADDRESS=0.0.0.0, its own port answers at 127.0.0.1 and at the computer's network address; the old one, given none, at 127.0.0.1 alone",
        not (b_dir / ".env").exists() and answers_at("127.0.0.1", port_b) and answers_at(net, port_b) and answers_at("127.0.0.1", front) and not answers_at(net, front) and not answers_at(net, port_a))
    replies, stop = [], threading.Event()

    def hammer():
        while not stop.is_set():
            got_ = ask(front, "/ping", timeout=5)
            replies.append((time.time(), got_.status, got_.code))
            time.sleep(0.003)
    th = threading.Thread(target=hammer, daemon=True)
    th.start()
    time.sleep(0.3)
    taken = _landing(port_b, "do=take&port=%d" % front, _landing(port_a, "do=share&pid=%d" % _landing(port_b, "do=pid")["pid"])["socket"].encode("ascii"))
    time.sleep(0.5)
    chk("...handed the port at another address, the new release does not take it: the old one still answers there", taken == {"taken": False} and ask(front, "/ping").code == code_a, (taken, ask(front, "/ping").code))
    leave(port_a)
    up = until(lambda: ask(front, "/ping", timeout=2).code == code_b and answers_at(net, front), 20.0)
    stop.set()
    th.join(10)
    said = (td / "b2.log").read_text(encoding="utf-8", errors="replace")
    chk("...once the old one lets it go, the front port is bound anew at the new address: the new code answers there at 127.0.0.1 and at the computer's network address, and its log says the moment nobody answered",
        up and "handed over at another address" in said and "nobody answered on it for about" in said and any(r[2] == code_a for r in replies) and replies[-1][2] == code_b, (up, said[-400:]))
    for p in (srv_a, srv_b):
        p.kill()
        p.wait(10)


def _selftest():
    import http.client
    import shutil
    import socket
    import subprocess
    import scratch
    import settings
    import threading
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), name, note if not cond else "")

    import fileio as fileio_
    import mix as mix_
    import saved_strategies as saved_
    hand_opens = {"p": {"asks": ["/candles?ticker=A", "/backtest?strategy=mix&name=m&res=x", "/book?spec=a", "/indicators?ticker=A&ind=rule%3AAAA",
                                 "/indicators?ticker=A&ind=ema%3A20%2Crule%3ABBB", "/indicators?ticker=A&ind=ema%3A20"]}}
    was_ = (fileio_.read_json, saved_.every, mix_.every, ask, _landing)
    asked = []

    def hand_read(path, *a, **k):                      # the page opens as a hand set holds them; nothing else of the store is read
        if Path(path).name == "opens.json":
            return hand_opens
        return was_[0](path, *a, **k)
    globals().update(ask=lambda port, path, timeout=None: (asked.append(path), Reply(secs=0.1, status=200))[1],
                     _landing=lambda *a, **k: (_ for _ in ()).throw(OSError("no old version in this rig")))
    fileio_.read_json = hand_read
    saved_.every = lambda: {"s1": {"spec": "rule:AAA", "universe": {"list": ["XYZ"]}}, "s2": {"spec": "rule:BBB"}}
    mix_.every = lambda: {"m1": {}}
    try:
        listed = what_the_user_can_load()
        verdict = warm(1, 2, log=lambda *_: None)
    finally:
        fileio_.read_json, saved_.every, mix_.every = was_[:3]
        globals().update(ask=was_[3], _landing=was_[4])
    want = ["/vocab?subjects=1", "/saved", "/mixes", "/candles?ticker=A", "/indicators?ticker=A&ind=ema%3A20"]
    chk("A LANDING CALCULATES NO STRATEGY: with two saved strategies (one with a universe), a mix, and page opens holding a /candles ask, a /backtest ask, a /book ask, an /indicators ask with a rule chip, one holding "
        "a rule beside a plain indicator, and one with a plain indicator, what the user can load is the three menus, the /candles ask and the plain /indicators ask - nothing else; the warm of that hand release asks exactly those (each once), "
        "and its verdict has today's keys",
        [p_ for _k, _n, p_ in listed] == want and sorted(asked) == sorted(want) and all(k_ in verdict for k_ in SAID + ("ready", "why", "secs")) and verdict["ready"] and verdict["asks"] == 5,
        ([p_ for _k, _n, p_ in listed], sorted(asked), verdict))
    replayed = []
    globals().update(ask=lambda port, path, timeout=None: (replayed.append(path), Reply(secs=0.1, status=200))[1],
                     _landing=lambda *a, **k: {"recent": ["/backtest?strategy=signal&spec=rule%3AAAA&res=1D", "/candles?ticker=A"]})
    try:
        replay(1, 2, log=lambda *_: None)
    finally:
        globals().update(ask=was_[3], _landing=was_[4])
    chk("...NOR DOES ITS REPLAY: the old version's last hour holding a /backtest and a /candles, only the /candles is asked of the new one", replayed == ["/candles?ticker=A"], replayed)
    asks = [("mix", "a", "/a"), ("mix", "b", "/b")]

    def five(t):                                       # an answer as ask() gives it, a Reply: its seconds, its status; a third number: the parts it refuses
        return Reply(secs=t[0], status=t[1], refused=t[2] if len(t) > 2 else 0)

    def hand(table):
        return lambda p: five(table[p])

    fast = (0.5, 200)
    v = a_pass(asks, hand({"/a": fast, "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("every ask answered: the pass stands", v["stands"] and not v["refused"] and not v["refused_once"] and not v["refused_by_both"], v)
    v = a_pass(asks, hand({"/a": (0.1, 500), "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("A REFUSAL HOLDS THE LANDING: the new code refuses what the old one answers, asked again too - the pass does not stand, and says which", not v["stands"] and "'a'" in v["refused"][0] and "500" in v["refused"][0], v)
    v = a_pass(asks, hand({"/a": (0.1, 500), "/b": fast}), hand({"/a": (0.1, 500), "/b": fast}))
    chk("a refusal the old code also gives is an answer, and is said", v["stands"] and v["refused_by_both"] == ["mix 'a'"], v)
    hiccup = {"n": 0}

    def gateway_once(p):                                  # the new version's reply carried another machine's refusal once (the broker's gateway at that second); asked again, it answered
        if p == "/a":
            hiccup["n"] += 1
            return five((0.1, 200, 1) if hiccup["n"] == 1 else fast)
        return five(fast)
    v = a_pass(asks, gateway_once, hand({"/a": fast, "/b": fast}))
    chk("A REFUSAL BORN OUTSIDE THE CODE FOLLOWS THE MOMENT: a reply refusing a part once where the old version answers, answering when asked again - the pass stands and says it",
        v["stands"] and "asked again, it answered" in (v["refused_once"] or [""])[0], v)
    v = a_pass(asks, hand({"/a": (0.1, 200, 1), "/b": fast}), hand({"/a": fast, "/b": fast}))
    v2 = a_pass(asks, hand({"/a": (0.1, 200, 1), "/b": fast}), hand({"/a": (0.1, 200, 2), "/b": fast}))
    chk("A REFUSAL INSIDE A REPLY IS A REFUSAL: a 200 that refuses a part where the old code answers it - the pass does not stand, and says the part; both refusing a part - said, it holds nothing",
        not v["stands"] and "refuses 1 part of its 200" in v["refused"][0] and v2["stands"] and v2["refused_by_both"] == ["mix 'a'"], (v, v2))
    import http.server as _hs

    class _Replies(_hs.BaseHTTPRequestHandler):           # replies as a server writes them: a chip refused beside one drawn, a status with no error, a binary reply
        BODIES = {"/chip": (b'{"meta": {"rule:a": {"error": "a while is a line"}, "rule:b": {"n": 3}}}', "application/json"),
                  "/status": (b'{"state": "current", "error": null}', "application/json"), "/candles": (b'"error": 1', "application/octet-stream")}

        def do_GET(self):
            body, kind = self.BODIES[self.path]
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    hs_ = _hs.ThreadingHTTPServer(("127.0.0.1", 0), _Replies)
    threading.Thread(target=hs_.serve_forever, daemon=True).start()
    try:
        read_ = {p_: ask(hs_.server_address[1], p_).refused for p_ in ("/chip", "/status", "/candles")}
    finally:
        hs_.shutdown()
    chk("the judge reads a reply as the page does: a chip refused inside a 200 is one refusal, an error holding nothing none, a binary reply none", read_ == {"/chip": 1, "/status": 0, "/candles": 0}, read_)
    v = a_pass(asks, hand({"/a": (0.1, 0), "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("no reply from the new version where the old one answers: the pass does not stand", not v["stands"], v)
    v = a_pass(asks, hand({"/a": (0.1, 0), "/b": fast}), hand({"/a": (0.1, 0), "/b": fast}))
    chk("the old version gone too says nothing against the new one", v["stands"], v)
    seen, theirs = [], [("mix", "a", "/backtest?x&W=126"), ("chart", "b", "/indicators?ticker=A&res=1D")]
    a_pass(theirs, lambda p: (seen.append(p), five((0.1, 500)))[1], lambda p: (seen.append(p), five(fast))[1])
    chk("NOTHING IS ASKED UNDER A MADE-UP KEY: every ask of either version is one the user makes, exactly as the user makes it - the refused one asked of the old version and again of the new",
        sorted(set(seen)) == sorted(p for _k, _n, p in theirs) and len(seen) == 6, seen)
    meet, met = threading.Barrier(4, timeout=30), []

    def meeting_ask(p):                                   # an ask answers only once four asks stand at once: asked one after another, the barrier breaks
        try:
            meet.wait()
            met.append(p)
        except threading.BrokenBarrierError:
            pass
        return five(fast)
    v = a_pass([("mix", "m%d" % i, "/m%d" % i) for i in range(8)], meeting_ask, meeting_ask, workers=4)
    chk("THE PASS'S ASKS OVERLAP IN TIME: eight asks with four workers, each answering only when four stand at once - all eight met (no clock read: asked one at a time, the barrier breaks)",
        v["stands"] and len(met) == 8, len(met))

    # two real servers, each from its own folder of code, handing over a real port
    td = Path(scratch.folder(prefix="orchard-landing-"))
    procs_ = []

    def free_ports(n):
        socks = [socket.socket() for _ in range(n)]
        for s in socks:
            s.bind(("127.0.0.1", 0))
        got = [s.getsockname()[1] for s in socks]
        for s in socks:
            s.close()
        return got

    def folder(name):
        d = td / name
        for sub in ("app", "library"):
            (d / sub).mkdir(parents=True)
            for f in (HERE.parent / sub).glob("*.py"):
                shutil.copy2(f, d / sub / f.name)
        for f in list(HERE.glob("*.html")) + list(HERE.glob("*.js")):
            shutil.copy2(f, d / "app" / f.name)
        shutil.copytree(HERE.parent / "library" / "data", d / "library" / "data", dirs_exist_ok=True)
        return d

    a_dir, b_dir = folder("a"), folder("b")
    with open(b_dir / "app" / "index.html", "ab") as f_:
        f_.write(b"\n<!-- another version of the page -->\n")                   # the new release serves another version of the page
    os.utime(b_dir / "library" / "paths.py", (1_700_000_000, 1_700_000_000))      # another version's code, by what the reply names
    front, port_a, port_b = free_ports(3)
    env = dict(settings.without(os.environ), ORCHARD_LOCAL=str(td / "local"), PYTHONIOENCODING="utf-8")   # a test's servers hold no setting of the machine: this computer only
    for k in ("ORCHARD_SUP_PID", "ORCHARD_KEPT", "ORCHARD_STATE", "ORCHARD_NOW"):
        env.pop(k, None)

    def serve(d, port, *more, given=None, log_as=None):
        log = open(td / ("%s.log" % (log_as or d.name)), "ab")
        p = subprocess.Popen([sys.executable, str(d / "app" / "serve.py"), str(port), "--worker", "--compute-off", *more], cwd=str(d / "app"), env=dict(env, **(given or {})), stdout=log, stderr=subprocess.STDOUT)
        procs_.append(p)
        deadline = time.time() + 60
        while time.time() < deadline:
            if ask(port, "/ping", timeout=2).status != 0:
                return p
            time.sleep(0.2)
        raise RuntimeError("the server on %d did not answer: %s" % (port, (td / ("%s.log" % (log_as or d.name))).read_text(encoding="utf-8", errors="replace")[-400:]))

    def answers_at(host, port):
        """A connection to the port at that address is taken."""
        try:
            socket.create_connection((host, port), timeout=2).close()
            return True
        except OSError:
            return False
    try:
        net = [a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")][:1]
    except OSError:
        net = []
    chk("this computer has a network address the rig can ask a server at", bool(net), net)
    net = net[0] if net else "192.0.2.1"

    try:
        srv_a = serve(a_dir, port_a, "--front", str(front))
        srv_b = serve(b_dir, port_b)
        code_a, code_b = ask(port_a, "/ping").code, ask(port_b, "/ping").code
        chk("two versions, each reply naming its own", code_a and code_b and code_a != code_b, (code_a, code_b))
        chk("the user's port is the first one's", ask(front, "/ping").code == code_a)
        chk("A SERVER GIVEN NO ADDRESS ANSWERS ON THIS COMPUTER ONLY: its own port and the front port answer on 127.0.0.1 and refuse a connection at the computer's network address",
            answers_at("127.0.0.1", port_a) and answers_at("127.0.0.1", front) and not answers_at(net, port_a) and not answers_at(net, front) and not answers_at(net, port_b))
        rel_file = td / "local" / "supervisor" / "releases.json"

        def set_releases(current, listed=None):        # the supervisor's set, as it writes it (whole, replaced): {port: (sha, page)}, oldest first
            listed = listed or {port_a: ("a", page_a), port_b: ("b", page_b)}
            rel_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_ = rel_file.with_suffix(".tmp")
            tmp_.write_text(json.dumps({"current": current, "releases": {str(p): {"sha": s, "page": g, "at": str(i + 1)} for i, (p, (s, g)) in enumerate(listed.items())}}), encoding="utf-8")
            os.replace(tmp_, rel_file)

        def life(page):                                # a page's life as its EventSource opens it, through the user's port: the stream's first words read
            s_ = socket.create_connection(("127.0.0.1", front), timeout=10)
            s_.sendall(("GET /life?orchard_page=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAccept: text/event-stream\r\n\r\n" % (page, front)).encode("ascii"))
            got_ = b""
            while b"retry:" not in got_:
                more_ = s_.recv(4096)
                if not more_:
                    break
                got_ += more_
            return s_, got_.decode("latin-1")

        def lives_of(port):
            return _landing(port, "do=page")["lives"]

        def until(cond, secs=10.0):
            t_ = time.time()
            while time.time() - t_ < secs:
                if cond():
                    return True
                time.sleep(0.1)
            return cond()

        def page_ask(path, page=None, method="GET"):    # an ask as the page makes it: its version on it
            c_ = http.client.HTTPConnection("127.0.0.1", front, timeout=30)
            c_.request(method, path, body=b"{}" if method == "POST" else None, headers={"X-Orchard-Page": page} if page else {})
            r_ = c_.getresponse()
            body_ = r_.read()
            c_.close()
            return r_.status, r_.getheader("X-Orchard-Code"), r_.getheader("X-Orchard-Page-Current"), body_
        page_a, page_b = _landing(port_a, "do=page")["page"], _landing(port_b, "do=page")["page"]
        set_releases(port_a)
        st_, _c, cur_, body_ = page_ask("/index.html?v=1")              # the page as it loads (the bare address is sent there)
        chk("THE PAGE CARRIES ITS VERSION (2026-11-10): the hash of its files, stamped in the page and on its own scripts' addresses; every reply names the current one; another version's files another hash",
            st_ == 200 and ('<meta name="orchard-page" content="%s">' % page_a) in body_.decode("utf-8") and ("core.js?orchard_page=%s" % page_a) in body_.decode("utf-8") and cur_ == page_a and page_a != page_b, (st_, cur_, page_a, page_b))
        life1, said1 = life(page_a)
        chk("A PAGE'S LIFE: one stream while it is open, counted by its release", said1.startswith("HTTP/1.1 200") and "text/event-stream" in said1 and until(lambda: lives_of(port_a) == 1), (said1[:200], lives_of(port_a)))
        replies, stop = [], threading.Event()

        def hammer():                                  # a new connection after another, as a page's asks: none may be refused, whatever the moment
            while not stop.is_set():
                got_ = ask(front, "/ping", timeout=5)
                replies.append((time.time(), got_.status, got_.code))
                time.sleep(0.003)
        th = threading.Thread(target=hammer, daemon=True)
        th.start()
        kept = http.client.HTTPConnection("127.0.0.1", front, timeout=10)     # a page's kept connection, idle at the moment of the switch
        kept.request("GET", "/ping")
        got = kept.getresponse()
        got.read()
        kept_was = got.getheader("X-Orchard-Code")
        flying = socket.create_connection(("127.0.0.1", front), timeout=10)    # an ask in flight at the switch: its body still coming, so it cannot finish yet
        flying.sendall(b"POST /nosuch HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: 5\r\n\r\n" % front)
        time.sleep(0.5)
        pid_b = _landing(port_b, "do=pid")["pid"]
        class_was = _class_of(pid_b)
        hand_over(port_a, port_b, front)
        time.sleep(0.5)
        chk("A RELEASE WAITS WHERE ITS STARTER STANDS AND TAKES THE FOREGROUND WITH THE PORT: at the class it was named while it warmed (below normal under the supervisor, which names it the landing's; idle when a session runs this rig and names nothing), normal once it answers the user", class_was == {"background": 0x4000, "session": 0x40}[env.get("ORCHARD_PRIORITY") or "session"] and _class_of(pid_b) == 0x20, (hex(class_was), env.get("ORCHARD_PRIORITY"), hex(_class_of(pid_b))))
        chk("both hold the port now: neither has gone", srv_a.poll() is None and srv_b.poll() is None)
        set_releases(port_b)
        leave(port_a)
        t_left = time.time() + 0.5
        time.sleep(2.0)
        chk("the old server waits for the ask in flight", srv_a.poll() is None)
        life1.settimeout(10)
        moved = b""
        while b"event: move" not in moved:
            more = life1.recv(4096)
            if not more:
                break
            moved += more
        chk("A SERVER LEAVING THE PORT TELLS EACH PAGE'S LIFE IT HOLDS TO MOVE", b"event: move" in moved, moved[-200:])
        flying.sendall(b"hello")
        flying.settimeout(10)
        answer = b""
        while b"\r\n\r\n" not in answer:
            more = flying.recv(4096)
            if not more:
                break
            answer += more
        flying.close()
        head = answer.decode("latin-1").lower()
        chk("the ask in flight at the switch is answered by the code that took it, and says its connection ends", code_a.lower() in head and "connection: close" in head, head[:300])
        life2, said2 = life(page_a)
        chk("...the page opens its next life through the user's port: the release answering the user relays it to the one the page lives on, which counts both",
            "text/event-stream" in said2 and until(lambda: lives_of(port_a) == 2), (said2[:200], lives_of(port_a)))
        life1.close()
        chk("...and then lets the first go: the old release counts one and stays, though it has left the port", until(lambda: lives_of(port_a) == 1) and srv_a.poll() is None, lives_of(port_a))
        import serve as _sv                                                    # the leaving server's wait for a connection's first ask
        time.sleep(max(0.0, t_left + _sv.FRESH_S - time.time()))               # the old release has left the port for longer than that wait

        def reply_of(sock):
            sock.settimeout(_sv.FRESH_S + 5)
            got_ = b""
            try:
                while True:
                    more_ = sock.recv(4096)
                    if not more_:
                        break
                    got_ += more_
            except OSError as ex:
                got_ += repr(ex).encode()
            sock.close()
            return got_
        silent = socket.create_connection(("127.0.0.1", port_a), timeout=10)   # a connection that never asks (a browser's spare)
        t_silent = time.time()
        late = socket.create_connection(("127.0.0.1", port_a), timeout=10)     # a relayed read's own connection, its ask sent a few of the sweep's turns after its accept
        time.sleep(0.5)
        late.sendall(b"GET /ping HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n" % port_a)
        got_late = reply_of(late)
        got_silent, silent_s = reply_of(silent), time.time() - t_silent
        chk("A RELEASE THAT HAS LEFT THE PORT WAITS FOR A CONNECTION'S FIRST ASK FROM THAT CONNECTION'S OWN ACCEPT: one accepted long after the leave and asked half a second later is answered, never closed with no reply (the release holding the port relayed that as 502 'compute child unreachable'); one that never asks is closed once that wait has passed",
            got_late.startswith(b"HTTP/1.1 ") and got_silent == b"" and _sv.FRESH_S - 0.5 <= silent_s <= _sv.FRESH_S + 2, (got_late[:120], got_silent[:120], round(silent_s, 2)))
        s_a, s_b = page_ask("/nosuch-a", page_a), page_ask("/nosuch-b")
        s_x, s_w = page_ask("/nosuch-x", "a-page-no-release-serves"), page_ask("/saved", page_a, "POST")
        chk("THE DOOR: a read from the old release's page is answered by the old code, through the user's port; an ask no page made by the code answering the user; every reply names the page the user should be on",
            s_a[1] == code_a and s_b[1] == code_b and s_a[2] == page_b and s_b[2] == page_b, (s_a[:3], s_b[:3]))
        chk("...a page no release serves is told to reload (409), and so is a write from the old release's page: a release that has left the port makes no write",
            s_x[0] == 409 and json.loads(s_x[3])["reload"] and s_w[0] == 409 and json.loads(s_w[3])["reload"], (s_x, s_w))
        asks_log = td / "local" / "logs" / "asks.jsonl"
        recs = [json.loads(x) for x in asks_log.read_text(encoding="utf-8").splitlines()] if asks_log.exists() else []
        mine = [r for r in recs if r["path"].startswith("/nosuch-a")]
        chk("ONE WRITER: the routed read is recorded once, where the page asked it, under the release that answered it - the old release wrote no line", len(mine) == 1 and mine[0]["code"] == "a", mine)
        life2.close()
        for _ in range(100):
            if srv_a.poll() is not None:
                break
            time.sleep(0.1)
        chk("and then, its last page's life ended, the old server exits on its own with nothing wrong", srv_a.poll() == 0, srv_a.poll())
        s_g = page_ask("/nosuch-a", page_a)
        chk("A RELEASE THAT HAS GONE: a read from its page is told to reload (409), though the set still lists it", s_g[0] == 409 and json.loads(s_g[3])["reload"], s_g)
        time.sleep(0.5)
        stop.set()
        th.join(10)
        refused = [r for r in replies if r[1] == 0]
        after = [r for r in replies if r[0] > t_left]
        chk("NEW CONNECTIONS THROUGH THE SWITCH: none refused, the old code's then the new's", replies and not refused and any(r[2] == code_a for r in replies) and any(r[2] == code_b for r in replies), (len(replies), len(refused)))
        chk("after the old one left, every reply names the new code", after and all(r[2] == code_b for r in after), [r[2] for r in after if r[2] != code_b][:3])
        try:
            kept.request("GET", "/ping")
            got = kept.getresponse()
        except (http.client.HTTPException, OSError):
            kept.close()
            kept.request("GET", "/ping")               # a browser opens a new one when a kept connection is gone
            got = kept.getresponse()
        got.read()
        chk("a page's kept connection was closed by the old server, and its next ask reaches the new code", kept_was == code_a and got.getheader("X-Orchard-Code") == code_b, (kept_was, got.getheader("X-Orchard-Code")))
        kept.close()
        chk("...the same address: the port taken from the old one stays where it was bound, this computer only", answers_at("127.0.0.1", front) and not answers_at(net, front))
        _page_half(chk, until, folder, serve, set_releases, lives_of, free_ports, front, port_b, page_b, code_b, srv_b)
        _another_address(chk, until, serve, a_dir, b_dir, td, free_ports, answers_at, net, procs_)
    finally:
        for p in procs_:
            if p.poll() is None:
                p.kill()
                p.wait(10)
        shutil.rmtree(td, ignore_errors=True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--watch" in sys.argv:
        at = sys.argv.index("--watch")
        sys.exit(0 if watch(int(sys.argv[at + 1]), sys.argv[at + 2]) else 1)
    if "--warm" in sys.argv:
        at = sys.argv.index("--warm")
        print(json.dumps(warm(int(sys.argv[at + 1]), int(sys.argv[at + 2]), log=lambda line: print(line, flush=True))), flush=True)
        sys.exit(0)
