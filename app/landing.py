# -*- coding: utf-8 -*-
"""A LANDING A PERSON NEVER NOTICES (2026-11-05: the app cannot switch to new code until that code answers as
fast as the old). What it is in the world: the code answering a person is a version, and a version is fit to answer once it has answered
everything a person can load; until then the one before it keeps answering. Port 8770 belongs to whichever version is fit.

  the warm      in the commit's own folder, on its own ports: what a person can load asked through the server's own door, the runs made first by
                eight processes at once (the kept files are read by every process, each under the code that made it, so nothing the old
                version reads is touched), then whole passes until one stands: nothing refused that the old version answers (a refusal
                the old version also gives is an answer). An ask over three seconds that took more of its own work than the old
                version's is said - the landing's list and an alert while the version answers - and holds nothing (
                2026-11-07: "performance is not too much of an issue at the moment"). A version that refuses what the old one answers
                stays out
  the hand-over the listening socket shared with the new server (a port with no gap and no hop); the old one stops accepting, closes its
                kept connections, finishes the asks in flight and exits
  the watch     --watch: the proof of a real landing. It reaches only the port a person uses, so it cannot warm the version it measures; each
                saved thing's first ask after the switch counts, its reply kept under no earlier ask; each reply names the code that made it

  python app/landing.py --warm <port> <the old version's port>    the last line is the verdict, as json
  python app/landing.py --watch <the port a person uses> <out.jsonl>    until the code answering has moved and every saved thing has been read once
  python app/landing.py --selftest                                the rig: the verdicts on hand asks, and two real servers handing over a port
"""
import concurrent.futures
import dataclasses
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ASK_STANDARD_S = 3.0
MAKERS = 8                                         # processes making runs at once: eight books took 281 s against about 1,500 s one after another, 4 GB of memory (measured 2026-11-05)
PASSES = 6                                         # whole passes before a version that keeps an ask over the standard stays out
PAIRS = 16                                         # THE SAME CODE NEVER READS SLOWER (2026-11-10): an ask is slower only when the new version took more of its own work than the old one in every one of this many pairs asked in turn - for the same code each pair is a coin, so the chance is 2^-16 an ask, whatever the noise (the least of three against the most of two said it of the same code on 17 of 164 asks)
MAKE_S = 3 * 3600                                  # a making past this has stopped: the version stays out
REPLAY_S = 120                                     # what the old version answered in the last hour, asked of the new one: never a condition, a bound


def _own_size(spec):
    """The candles a strategy decides on, when its rows name them; the world's own when they read the chart's."""
    import dataset_query as dq
    import indicators as I
    import rule_strategy as RS
    import rules as RL
    try:
        return RS.own_res(RL.decode(I.split_costs(I.resolve(spec))[0])) or dq.SIZE
    except ValueError:
        return dq.SIZE


def what_can_load():
    """[(kind, name, path)]: what must be held before a switch - everything a person can load, asked as the page asks it: the menu, every saved strategy as the Strategy box, the chart's trades and the chart's chip ask it, every saved mix in the Strategy box and on the chart, and each page's newest open."""
    import dataset_query as dq
    import exchange_time as XT
    import mix as MX
    import saved_strategies as SS
    ds = dq._load()
    first = int(ds["matrix"]["starts"][0]) // 1_000_000
    now = XT.now_ns() // 1_000_000
    any_chart = dq.holder_of("SPY", ds)
    window = "&W=126&t0=%d&t1=%d&benchmark=%s" % (first, now, urllib.parse.quote(any_chart))
    out = [("menu", "what each subject takes", "/vocab?subjects=1"), ("menu", "the saved strategies", "/saved"), ("menu", "the saved mixes", "/mixes")]
    for name, recipe in SS.every().items():
        spec = recipe["spec"]                                     # a saved strategy is its spec, asked as the page asks it (saved_strategies refuses a save without one)
        size, q = _own_size(spec), urllib.parse.quote(spec)
        u = recipe.get("universe") or {}
        if u:
            pane = "/backtest?strategy=signal" + window + "&res=" + size + "&spec=" + q + "&col=" + q + "&exec=open"
            out.append(("strategy", name, pane))
            out.append(("chart trades", name, pane + "&view=chart"))   # THE CHART'S TRADES: the same book through the moment its data reaches, as the page asks it (its key and view=chart)
        chart = (u.get("list") or [any_chart])[0]
        out.append(("chart", name, "/indicators?ticker=" + urllib.parse.quote(chart) + "&res=" + size + "&ind=" + q))
    for name, M in MX.every().items():
        try:
            size = _own_size(MX.sleeves_of(M)[0]["specs"][0])
        except (ValueError, IndexError, KeyError):
            size = dq.SIZE
        pane = "/backtest?strategy=mix&name=" + urllib.parse.quote(name) + "&mixv=warm" + window + "&res=" + size
        out.append(("mix", name, pane))
        out.append(("mix chart trades", name, pane + "&view=chart"))
    return out + the_page_opens()


def the_page_opens():
    """[("open", whose, path)]: what each browser's newest page open asked to show the view it restored (serve's opens.json; 2026-11-07, the
    session: a release is not fit until it answers those within the standard too) - asked as a person asked them."""
    import fileio
    import paths
    try:
        opens = fileio.read_json(paths.STATE / "opens.json")
    except FileNotFoundError:                          # no page has opened here yet: nothing to ask; a file that cannot be read is an error, and travels up
        return []
    return [("open", "%s's page open" % browser, path) for browser, o in sorted(opens.items()) for path in o.get("asks", [])]


def _specs_to_make():
    """Every strategy a saved thing runs, once: what the eight processes make."""
    import mix as MX
    import saved_strategies as SS
    specs = {r["spec"] for r in SS.every().values() if r.get("universe")}
    for M in MX.every().values():
        try:
            specs |= {s for sl in MX.sleeves_of(M) for s in sl["specs"]}
        except (ValueError, KeyError):
            pass                                       # a mix that cannot say its sleeves: the pass asks it and the server's word stands
    return sorted(s for s in specs if s)


def _make_one(spec):
    """One strategy's run and book, kept where every process reads them. A refusal is the pass's to judge."""
    import indicators as I
    import rule_strategy as RS
    import rules as RL
    import strategy as S
    t0 = time.time()
    try:
        rule = RL.decode(I.split_costs(I.resolve(spec))[0])
        own = RS.own_res(rule)
        if rule.get("universe") and own:
            S.book_fills(spec, own)
        return round(time.time() - t0, 1), None
    except Exception as ex:
        return round(time.time() - t0, 1), "%s: %s" % (type(ex).__name__, str(ex)[:160])


def make_all(log=print):
    """The runs, made by MAKERS processes before the server is asked: nothing moved costs a look at each key."""
    specs = _specs_to_make()
    t0 = time.time()
    slowest, failed = 0.0, 0
    with concurrent.futures.ProcessPoolExecutor(MAKERS) as pool:                 # each stands where the warm stands (env.stand_as: the landing's)
        for secs, why in pool.map(_make_one, specs, timeout=MAKE_S):
            slowest = max(slowest, secs)
            if why:
                failed += 1
    log("%d strategies made or found in %.0f s by %d processes, the slowest %.0f s, %d refused" % (len(specs), time.time() - t0, MAKERS, slowest, failed))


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
    work: str | None = None                        # the ask's own work in ms, as the process that computed it says (X-Ask-Work)
    refused: int = 0                               # the parts of the reply it refuses: said.refusals over its own bytes, as the page reads them


def ask(port, path, timeout=None):
    """One ask through a server's own door, as the machine's: -> Reply."""
    import said
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers={"X-Orchard-Machine": "1"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return Reply(secs=time.perf_counter() - t0, status=r.status, code=r.headers.get("X-Orchard-Code"), made=r.headers.get("X-Orchard-Made"), work=r.headers.get("X-Ask-Work"),
                         refused=said.refusals(body, r.headers.get("Content-Type")))
    except urllib.error.HTTPError as e:
        e.read()
        return Reply(secs=time.perf_counter() - t0, status=e.code, code=e.headers.get("X-Orchard-Code"), made=e.headers.get("X-Orchard-Made"), work=e.headers.get("X-Ask-Work"))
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


def _unread(path):
    """The same ask under a key no ask has read, so the old version's reply memo cannot flatter it: a real landing held a version on 5.0 s against a memoised 0.0 s, and on 16.0 s against 13.3 s, one sample against one."""
    _UNREAD[0] += 1
    return re.sub(r"&W=\d+", "&W=%d" % (1000 + _UNREAD[0]), path)


_UNREAD = [0]


def _work(got):
    """An answer's own work in seconds, as the process that computed it says: what its code cost, whatever else the machine was doing and at whatever standing the release stood (a release warming stands below normal, 2026-11-06). An answer that says none is judged by its time."""
    return float(got.work) / 1000 if got.work else got.secs


def _in_turn(path, new, old):
    """THE TWO VERSIONS ASKED IN TURN (2026-11-10, the bar said slower of the same code - 17 of 164 asks, the new one's own work 0.99 to 1.02 of the old one's at the median): pairs, the
    new version first in one and the old one first in the next, so what the machine does meanwhile falls on both; each pair under keys no ask has read. Stops at the first pair where the new
    version took no more of its own work than the old one. -> ([new work], [old work], [old seconds]), one of each a pair."""
    nw, ow, osecs = [], [], []
    for k in range(PAIRS):
        if k % 2 == 0:
            gn = new(_unread(path))
            go = old(_unread(path))
        else:
            go = old(_unread(path))
            gn = new(_unread(path))
        nw.append(_work(gn))
        ow.append(_work(go))
        osecs.append(go.secs)
        if nw[-1] <= ow[-1]:
            break
    return nw, ow, osecs


def _refused_in_turn(path, new, old):
    """A REFUSAL ASKED IN TURN: the new version refused where the old one answered - the two asked again in pairs, the new one first in one pair and
    the old one first in the next, each under keys no ask has read. A refusal born outside the code under judgment (the broker's gateway, the
    vendor's reply) follows the moment, so it stops, or reaches the old version too, within a pair or two; the code's own refuses in every one.
    -> (the pairs asked, True: the new one answered in the last, None: both refused in it, False: the new one refused in every pair the old one answered)."""
    for k in range(PAIRS):
        if k % 2 == 0:
            gn = new(_unread(path))
            go = old(_unread(path))
        else:
            go = old(_unread(path))
            gn = new(_unread(path))
        if answered(gn):
            return k + 1, True
        if not answered(go):
            return k + 1, None
    return PAIRS, False


def a_pass(asks, new, old, log=print):
    """One whole pass. new, old: path -> its Reply. -> {stands, refused, refused_by_both, refused_once, slower, slow_on_both, first_reads}. Over the standard is a person's experience, the clock, the ask asked again at once so its
    own memory is back (a whole pass evicts what each ask left: a real warm held a version on 9.3 s against the old one's 2.6 s, though the old one takes 10 s over the same whole pass). Slower than the old
    version is the code's own work, never the clock: the new release warms below normal beside the old one in the foreground (a third real warm held one on 3.0 s against 2.8 s). Slower means the new
    one took more of its own work than the old one in every one of PAIRS pairs asked in turn (_in_turn): no margin set by hand, and the same code reads slower with a chance of 2^-PAIRS. A refusal the
    old version gives too is an answer, and is said.
    A PASS STANDS UNLESS THE NEW CODE REFUSES WHAT THE OLD ONE ANSWERS (2026-11-07: the bar held
    a correctness fix over 0.4 s): slower is said, never a hold."""
    import statistics
    refused, refused_both, refused_once, slower, both, first_reads = [], [], [], [], [], []
    for kind, name, path in asks:
        got = new(path)
        if not answered(got):
            was = old(_unread(path))
            if not answered(was):
                refused_both.append("%s %r" % (kind, name))
            else:
                pairs, how = _refused_in_turn(path, new, old)
                again = new(path) if how else None
                if how is False:
                    refused.append("%s %r: the new code %s, the old one %s, in every one of %d pairs asked in turn" % (kind, name, _as(got), _as(was), pairs))
                elif how and not answered(again):
                    refused.append("%s %r: its own key %s while a fresh key answered in pair %d" % (kind, name, _as(again), pairs))
                elif how:
                    refused_once.append("%s %r: the new code %s where the old one %s; asked again in turn it answered in pair %d, and so did the ask itself" % (kind, name, _as(got), _as(was), pairs))
                else:
                    refused_once.append("%s %r: the new code %s where the old one %s; asked again in turn, both refused in pair %d, the new one alone in %d pairs before it" % (kind, name, _as(got), _as(was), pairs, pairs - 1))
        if got.secs <= ASK_STANDARD_S:
            continue
        mine = [got, new(_unread(path)), new(_unread(path))]
        secs = min(g.secs for g in mine)
        if secs <= ASK_STANDARD_S:
            first_reads.append("%s %r: %.1f s, then %.1f s" % (kind, name, got.secs, secs))
            continue
        nw, ow, osecs = _in_turn(path, new, old)
        if len(nw) == PAIRS and nw[-1] > ow[-1]:
            slower.append("%s %r: %.1f s, the old one %.1f s; more of its own work in every one of %d pairs asked in turn, %.2f s against %.2f s at the median"
                          % (kind, name, secs, min(osecs), PAIRS, statistics.median(nw), statistics.median(ow)))
        else:
            both.append("%s %r: %.1f s, the old one %.1f s; its own work %.2f s against the old one's %.2f s in pair %d" % (kind, name, secs, min(osecs), nw[-1], ow[-1], len(nw)))
    return {"stands": not refused, "refused": refused, "refused_by_both": refused_both, "refused_once": refused_once, "slower": slower, "slow_on_both": both, "first_reads": first_reads}


def until_it_stands(asks, new, old, passes=PASSES, log=print):
    """Whole passes until one stands. -> the verdict: {ready, why, passes, slower, slow_on_both}."""
    last = None
    for n in range(1, passes + 1):
        t0 = time.time()
        last = a_pass(asks, new, old, log)
        log("pass %d: %d asks in %.0f s, %d refused, %d refused by the old version too, %d slower than the old version, %d slow on both" % (n, len(asks), time.time() - t0, len(last["refused"]), len(last["refused_by_both"]), len(last["slower"]), len(last["slow_on_both"])))
        if last["stands"]:
            return {"ready": True, "why": "", "passes": n, "slower": last["slower"], "slow_on_both": last["slow_on_both"], "first_reads": last["first_reads"], "refused_by_both": last["refused_by_both"], "refused_once": last["refused_once"]}
    said = last["refused"][:6]
    return {"ready": False, "why": "after %d passes: %s" % (passes, "; ".join(said)), "passes": passes, "slow_on_both": last["slow_on_both"]}


def replay(port, old_port, log=print):
    """What the version answering a person answered in the last hour, asked of the new one: the open view, read before a person asks it. A bound, never a condition (anything else may stay a slower first read)."""
    try:
        recent = _landing(int(os.environ.get("ORCHARD_ANSWERING_PORT") or old_port), "do=recent")["recent"]
    except (OSError, ValueError, KeyError) as ex:
        log("the old version's last hour could not be read: %s" % str(ex)[:120])
        return
    t0, done = time.time(), 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for got in pool.map(lambda p: None if time.time() - t0 > REPLAY_S else ask(port, p, timeout=REPLAY_S), recent):
            done += got is not None
    log("%d of the old version's %d asks of the last hour asked of the new one in %.0f s" % (done, len(recent), time.time() - t0))


def warm(port, old_port, log=print):
    """The whole warm: -> the verdict."""
    t0 = time.time()
    make_all(log)
    asks = what_can_load()
    verdict = until_it_stands(asks, lambda p: ask(port, p), lambda p: ask(old_port, p), log=log)
    if verdict["ready"]:
        replay(port, old_port, log)
    verdict["secs"] = round(time.time() - t0, 1)
    return verdict


# ---- the hand-over: the supervisor's, on the two servers' own ports --------------------------------------------------------------
def _landing(port, what, body=b""):
    req = urllib.request.Request("http://127.0.0.1:%d/landing?%s" % (port, what), method="POST", data=body)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def hand_over(old_port, new_port, front):
    """The port a person uses, held by the new server from this moment; the old one still holds it until told to leave. A server that is gone gives nothing to share: the new one binds it. The socket is shared with the process the new server says it is (a virtual environment's python.exe is a launcher: the pid a parent holds is not the interpreter's)."""
    try:
        held = _landing(old_port, "do=share&pid=%d" % _landing(new_port, "do=pid")["pid"])["socket"]
    except OSError:
        held = ""
    _landing(new_port, "do=take&port=%d" % front, held.encode("ascii"))
    _landing(new_port, "do=foreground")


def leave(old_port):
    """The old server stops accepting, closes its kept connections, finishes what is in flight and exits."""
    try:
        _landing(old_port, "do=leave")
    except OSError:
        pass                                           # gone already: nothing to leave


# ---- the proof of a real landing -------------------------------------------------------------------------------------------------
def watch(front, out, log=print):
    """Asks through the port a person uses only, one every second or so, naming what answered; when the code moves, every saved thing is read once, each reply under a key no ask has read, and the verdict is what those first reads took. It cannot warm the new version: until the switch nothing here reaches it."""
    import dataset_query as dq
    asks = what_can_load()
    ds = dq._load()
    names = [m["t"] for m in ds["recs"] if m.get("sp")]
    any_chart = urllib.parse.quote(dq.holder_of("SPY", ds))
    rows, seen = [], None
    n = 0

    def one(kind, name, path, first):
        nonlocal n
        n += 1
        fresh = re.sub(r"&W=\d+", "&W=%d" % (200 + n), path)   # a W no ask has read: the reply's memo cannot answer it, the run underneath is the kept one
        fresh = fresh.replace("ticker=" + any_chart, "ticker=" + urllib.parse.quote(names[n % len(names)]))   # a chart no ask has read: the book underneath is the kept one
        got = ask(front, fresh)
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
    runs = [int(r["made"] or 0) for r in firsts if r["kind"] in ("strategy", "mix")]
    verdict = {"asks": len(firsts), "slowest": max(r["secs"] for r in firsts), "over": [(r["kind"], r["name"], r["secs"]) for r in over], "wrong_code": len(wrong), "unanswered": len(lost), "refused": [(r["kind"], r["name"], r["status"], r["refused"]) for r in firsts if r["status"] >= 400 or r["refused"]], "runs_made_in_the_first_reads": max(runs) - min(runs) if runs else 0}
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
    """THE PAGE'S HALF (2026-11-10; core.js): real pages in a real browser, served by release B through the port a person
    uses, while B leaves the port for C (another version of the page). Each page names its version on its asks and its life; told to move,
    it opens its next life before it lets the first go (B never counts fewer than its pages); a page of the old version stays while a person can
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
            chk("TOLD TO MOVE, A PAGE OPENS ITS NEXT LIFE THROUGH THE PORT A PERSON USES BEFORE IT LETS THE FIRST GO (the browser's own record: the next life's reply, then the first's end): the old release never counts fewer lives than its open pages, and stays",
                moved and orders == ["ok"] * 3 and low[0] >= 3 and lives_of(port_b) == 3 and srv_b.poll() is None, (orders, [rel(p) for p in pages], low[0], lives_of(port_b), srv_b.poll()))
            st_, code_, cur_ = ev(p1, "() => fetch('/nosuch-page').then(r => [r.status, r.headers.get('X-Orchard-Code'), r.headers.get('X-Orchard-Page-Current')])") or (None, None, None)
            chk("A PAGE STAYS ON THE RELEASE THAT SERVED IT while a person can see it: its read is answered by the old code through the port a person uses (its version rides on the ask), the reply names the current page, the page stays",
                code_ == code_b and cur_ == page_c and marked(p1) and (rel(p1) or {}).get("current") == page_c, (st_, code_, cur_, rel(p1)))
            ring_ = ev(p1, "async () => { const gz = await new Response(new Blob(['{}']).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer(); const r = await fetch('/ring?browser=rig&page=p1', { method: 'POST', body: gz }); return [r.status, r.headers.get('X-Orchard-Code')]; }")
            time.sleep(1.0)
            chk("...what it says of itself (a ring frame) is taken by the release answering a person, and the page stays", ring_ == [200, code_c] and marked(p1), (ring_, rel(p1)))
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


def _selftest():
    import http.client
    import shutil
    import socket
    import subprocess
    import tempfile
    import threading
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), name, note if not cond else "")

    asks = [("mix", "a", "/a"), ("mix", "b", "/b")]

    def five(t, work=None):                            # an answer as ask() gives it, a Reply: the work the process says, the clock's seconds unless told; a third number: the parts it refuses
        return Reply(secs=t[0], status=t[1], work="%.1f" % ((t[0] if work is None else work) * 1000), refused=t[2] if len(t) > 2 else 0)

    def hand(table):
        return lambda p: five(table[p])

    fast, slow3 = (0.5, 200), (ASK_STANDARD_S + 1, 200)
    v = a_pass(asks, hand({"/a": fast, "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("every ask within the standard: the pass stands", v["stands"] and not v["refused"] and not v["slower"], v)
    v = a_pass(asks, hand({"/a": (0.1, 500), "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("the new code refuses what the old one answers: the pass does not stand, and says which", not v["stands"] and "'a'" in v["refused"][0], v)
    v = a_pass(asks, hand({"/a": (0.1, 500), "/b": fast}), hand({"/a": (0.1, 500), "/b": fast}))
    chk("a refusal the old code also gives is an answer, and is said", v["stands"] and v["refused_by_both"] == ["mix 'a'"], v)
    hiccup = {"n": 0}

    def gateway_once(p):                                  # the new version's reply carried another machine's refusal once (the broker's gateway at that second); asked again, it answered
        if p.split("&W=")[0] == "/a":
            hiccup["n"] += 1
            return five((0.1, 200, 1) if hiccup["n"] == 1 else fast)
        return five(fast)
    vh = a_pass(asks, gateway_once, hand({"/a": fast, "/b": fast}))
    own_key = "/backtest?a&W=126"
    vo = until_it_stands([("mix", "a", own_key)], lambda p: five((0.1, 200, 1) if p == own_key else fast), lambda p: five(fast), passes=2, log=lambda *_: None)
    chk("A PASS STANDS ON THE ASK A PERSON WILL MAKE: the ask's own key refusing on every ask while every fresh key answers - no pass stands, and the verdict says the ask's own key refused",
        not vo["ready"] and "its own key refuses 1 part of its 200 while a fresh key answered in pair 1" in vo["why"], vo)
    down = {"n": 0}

    def old_goes_down(p):                                 # the other machine went down between the two versions' asks: the old version answered once, then refused too
        if p.split("&W=")[0] == "/a":
            down["n"] += 1
            return five(fast if down["n"] == 1 else (0.1, 200, 1))
        return five(fast)
    vd = a_pass(asks, hand({"/a": (0.1, 200, 1), "/b": fast}), old_goes_down)
    chk("A REFUSAL BORN OUTSIDE THE CODE FOLLOWS THE MOMENT: a reply refusing a part once where the old version answers, then answering when the two are asked again in turn - "
        "the pass stands and says it; the other machine going down between the two asks - both refuse in a pair: said, it holds nothing",
        vh["stands"] and "it answered in pair 1, and so did the ask itself" in (vh["refused_once"] or [""])[0]
        and vd["stands"] and "both refused in pair 1, the new one alone in 0 pairs before it" in (vd["refused_once"] or [""])[0], (vh, vd))
    v = a_pass(asks, hand({"/a": (0.1, 200, 1), "/b": fast}), hand({"/a": fast, "/b": fast}))
    v2 = a_pass(asks, hand({"/a": (0.1, 200, 1), "/b": fast}), hand({"/a": (0.1, 200, 2), "/b": fast}))
    chk("A REFUSAL INSIDE A REPLY IS A REFUSAL: a 200 that refuses a part where the old code answers it - the pass does not stand, and says the part; both refusing a part - said, it holds nothing",
        not v["stands"] and "refuses 1 part of its 200" in v["refused"][0] and "in every one of %d pairs asked in turn" % PAIRS in v["refused"][0] and v2["stands"] and v2["refused_by_both"] == ["mix 'a'"], (v, v2))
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
    v = a_pass(asks, hand({"/a": slow3, "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("over the standard and more of its own work than the old one: the pass stands, the ask said on the slower list", v["stands"] and len(v["slower"]) == 1, v)
    v = a_pass(asks, hand({"/a": slow3, "/b": fast}), hand({"/a": (ASK_STANDARD_S + 2, 200), "/b": fast}))
    chk("over the standard and no slower than the old one: on the list, it holds nothing", v["stands"] and len(v["slow_on_both"]) == 1, v)
    v = a_pass(asks, hand({"/a": (0.1, 0), "/b": fast}), hand({"/a": fast, "/b": fast}))
    chk("no reply from the new version where the old one answers: the pass does not stand", not v["stands"], v)
    seen = []
    a_pass([("mix", "a", "/backtest?x&W=126")], lambda p: five((0.1, 500)), lambda p: (seen.append(p), five((0.1, 200)))[1])
    chk("the old version is asked under a key no ask has read, so its reply memo cannot flatter it", seen and "&W=126" not in seen[0] and "&W=" in seen[0], seen)
    import itertools
    picks = itertools.chain([(ASK_STANDARD_S + 5, 200), (ASK_STANDARD_S + 1, 200), (ASK_STANDARD_S + 3, 200)], itertools.repeat((ASK_STANDARD_S + 1, 200)))
    v = until_it_stands([("mix", "a", "/a")], lambda p: five(next(picks)), lambda p: five((ASK_STANDARD_S + 2, 200)), passes=3, log=lambda *_: None)
    chk("each version's best is what is compared: a busy machine's one slow sample holds nothing", v["ready"] and v["passes"] == 1 and len(v["slow_on_both"]) == 1, v)
    v = a_pass([("mix", "a", "/a")], lambda p: five((ASK_STANDARD_S + 0.5, 200), work=1.9), lambda p: five((2.8, 200), work=2.0))
    chk("A RELEASE WARMING BELOW NORMAL is slower on the clock, not in its own work: the old one in the foreground 2.8 s, the new one 3.5 s, the same work: not held", v["stands"] and len(v["slow_on_both"]) == 1, v)
    v = a_pass([("mix", "a", "/a")], lambda p: five((ASK_STANDARD_S + 0.5, 200), work=2.6), lambda p: five((2.8, 200), work=2.0))
    chk("...and more work than the old one in every pair asked in turn is slower, said", v["stands"] and "every one of %d pairs" % PAIRS in v["slower"][0], v)
    # THE SAME CODE NEVER READS SLOWER (2026-11-10: the least of three against the most of two said it of the same code on 17 of 164 asks, two servers of one commit)
    import random
    rnd = random.Random(20261110)
    same = lambda p: five((ASK_STANDARD_S + 1, 200), work=rnd.gauss(2.0, 0.15))
    many = [("mix", "m%d" % i, "/m%d" % i) for i in range(400)]
    v = a_pass(many, same, same)
    chk("THE SAME CODE NEVER READS SLOWER: 400 asks over the standard, both versions' own work drawn from one spread - not one said slower", v["stands"] and not v["slower"] and len(v["slow_on_both"]) == 400, len(v["slower"]))
    order = []
    a_pass([("mix", "a", "/a")], lambda p: (order.append("new"), five((ASK_STANDARD_S + 1, 200), work=2.6))[1], lambda p: (order.append("old"), five((2.8, 200), work=2.0))[1])
    chk("...the two asked in turn: the new one first in one pair, the old one first in the next, each pair under keys no ask has read, every pair asked while the new one takes more",
        order[:3] == ["new"] * 3 and order[3:] == ["new", "old", "old", "new"] * (PAIRS // 2), order[:12])
    picks = iter([(ASK_STANDARD_S + 6, 200), fast, fast])
    v = until_it_stands([("mix", "a", "/a")], lambda p: five(next(picks)), lambda p: five(fast), passes=3, log=lambda *_: None)
    chk("over the standard only until its memory is back: it holds nothing, and is said, for a whole pass evicts what the old version keeps", v["ready"] and v["first_reads"] and not v["slow_on_both"], v)
    v = a_pass(asks, hand({"/a": (0.1, 0), "/b": fast}), hand({"/a": (0.1, 0), "/b": fast}))
    chk("the old version gone too says nothing against the new one", v["stands"], v)
    turns = {"n": 0}

    def warming(p):
        if p.split("&W=")[0] == "/a":
            turns["n"] += 1
            return five((0.1, 500) if turns["n"] <= 1 + PAIRS else fast)   # every ask of the first pass refused: its own and the new one's in each pair asked in turn
        return five(fast)
    v = until_it_stands(asks, warming, hand({"/a": fast, "/b": fast}), log=lambda *_: None)
    chk("passes until one stands: a first making refused through a whole pass, the next pass answered", v["ready"] and v["passes"] == 2, v)
    v = until_it_stands(asks, hand({"/a": slow3, "/b": fast}), hand({"/a": fast, "/b": fast}), passes=2, log=lambda *_: None)
    v2 = until_it_stands(asks, hand({"/a": (0.1, 500), "/b": fast}), hand({"/a": fast, "/b": fast}), passes=2, log=lambda *_: None)
    chk("A SLOWER RELEASE LANDS, A REFUSING ONE STAYS OUT (2026-11-07: performance is not too much of an issue at the moment): more of its own work "
        "than the old version on every pass - ready, the ask on the verdict's slower list; refusing what the old one answers on every pass - out, and says why",
        v["ready"] and v["passes"] == 1 and len(v["slower"]) == 1 and "'a'" in v["slower"][0] and not v2["ready"] and "'a'" in v2["why"] and "500" in v2["why"], (v, v2))

    # two real servers, each from its own folder of code, handing over a real port
    td = Path(tempfile.mkdtemp(prefix="orchard-landing-"))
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
    env = dict(os.environ, ORCHARD_LOCAL=str(td / "local"), PYTHONIOENCODING="utf-8")
    for k in ("ORCHARD_SUP_PID", "ORCHARD_KEPT", "ORCHARD_STATE", "ORCHARD_NOW"):
        env.pop(k, None)

    def serve(d, port, *more):
        log = open(td / ("%s.log" % d.name), "ab")
        p = subprocess.Popen([sys.executable, str(d / "app" / "serve.py"), str(port), "--worker", "--compute-off", *more], cwd=str(d / "app"), env=env, stdout=log, stderr=subprocess.STDOUT)
        procs_.append(p)
        deadline = time.time() + 60
        while time.time() < deadline:
            if ask(port, "/ping", timeout=2).status != 0:
                return p
            time.sleep(0.2)
        raise RuntimeError("the server on %d did not answer: %s" % (port, (td / ("%s.log" % d.name)).read_text(encoding="utf-8", errors="replace")[-400:]))

    try:
        srv_a = serve(a_dir, port_a, "--front", str(front))
        srv_b = serve(b_dir, port_b)
        code_a, code_b = ask(port_a, "/ping").code, ask(port_b, "/ping").code
        chk("two versions, each reply naming its own", code_a and code_b and code_a != code_b, (code_a, code_b))
        chk("the port a person uses is the first one's", ask(front, "/ping").code == code_a)
        rel_file = td / "local" / "supervisor" / "releases.json"

        def set_releases(current, listed=None):        # the supervisor's set, as it writes it (whole, replaced): {port: (sha, page)}, oldest first
            listed = listed or {port_a: ("a", page_a), port_b: ("b", page_b)}
            rel_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_ = rel_file.with_suffix(".tmp")
            tmp_.write_text(json.dumps({"current": current, "releases": {str(p): {"sha": s, "page": g, "at": str(i + 1)} for i, (p, (s, g)) in enumerate(listed.items())}}), encoding="utf-8")
            os.replace(tmp_, rel_file)

        def life(page):
            s_ = socket.create_connection(("127.0.0.1", front), timeout=10)
            s_.sendall(("GET /life?orchard_page=%s HTTP/1.1\r\nHost: x\r\nAccept: text/event-stream\r\n\r\n" % page).encode("ascii"))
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
        flying.sendall(b"POST /nosuch HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\n")
        time.sleep(0.5)
        pid_b = _landing(port_b, "do=pid")["pid"]
        class_was = _class_of(pid_b)
        hand_over(port_a, port_b, front)
        time.sleep(0.5)
        chk("A RELEASE WAITS WHERE ITS STARTER STANDS AND TAKES THE FOREGROUND WITH THE PORT: at the class it was named while it warmed (below normal under the supervisor, which names it the landing's; idle when a session runs this rig and names nothing), normal once it answers a person", class_was == {"background": 0x4000, "session": 0x40}[env.get("ORCHARD_PRIORITY") or "session"] and _class_of(pid_b) == 0x20, (hex(class_was), env.get("ORCHARD_PRIORITY"), hex(_class_of(pid_b))))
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
        chk("...the page opens its next life through the port a person uses: the release answering a person relays it to the one the page lives on, which counts both",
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
        late.sendall(b"GET /ping HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        got_late = reply_of(late)
        got_silent, silent_s = reply_of(silent), time.time() - t_silent
        chk("A RELEASE THAT HAS LEFT THE PORT WAITS FOR A CONNECTION'S FIRST ASK FROM THAT CONNECTION'S OWN ACCEPT: one accepted long after the leave and asked half a second later is answered, never closed with no reply (the release holding the port relayed that as 502 'compute child unreachable'); one that never asks is closed once that wait has passed",
            got_late.startswith(b"HTTP/1.1 ") and got_silent == b"" and _sv.FRESH_S - 0.5 <= silent_s <= _sv.FRESH_S + 2, (got_late[:120], got_silent[:120], round(silent_s, 2)))
        s_a, s_b = page_ask("/nosuch-a", page_a), page_ask("/nosuch-b")
        s_x, s_w = page_ask("/nosuch-x", "a-page-no-release-serves"), page_ask("/saved", page_a, "POST")
        chk("THE DOOR: a read from the old release's page is answered by the old code, through the port a person uses; an ask no page made by the code answering a person; every reply names the page it should be on",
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
        _page_half(chk, until, folder, serve, set_releases, lives_of, free_ports, front, port_b, page_b, code_b, srv_b)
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
