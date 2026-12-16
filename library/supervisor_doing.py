"""WHAT THE SUPERVISOR IS DOING NOW. What it is in the world: the machine's supervisor runs one heavy thing at a time on its code duty - a
gate (a commit's rigs and suite), a landing (a new version warmed beside the one answering) or the nightly (the whole suite and its
harnesses on the frozen world) - and while one runs, anything else heavy on the machine spoils its timing. The fact is born in the
supervisor (Code.under_way, set where each is entered, cleared where it ends) and served in its status (code.under_way); this is the one
reading of it for anything on the machine. Reading the gate's log text for it is the old path.

  doing(url=STATUS)    -> Doing(word, what, sha, since, said)
      word  "under way"           a gate, a landing or the nightly runs: what, sha, since say which and from when
            "nothing under way"   the supervisor answers and says none runs
            "no supervisor"       nothing listens on its port: nothing of its runs (they run inside it)
            "does not say"        it answers otherwise - not in time, not JSON, or a supervisor whose code predates code.under_way
      said  the one line a person reads

AN INSTANCE THAT YIELDS. Whether an instance yields to the supervisor's runs is a fact of the instance, like its moment: born where it is
stood - its state's maker names YIELDS in its environment (proving.bench: a research bench, and the instance a judgment asks) - and read
once, at import, by every process of it (serve.py's worker and its compute children inherit it). Live, dev, the standing proving server,
the gate's and the suite's instances never name it (the gate's would wait on itself), so for them `yields.held()` is None at no cost.

  yields.held()            -> the Doing it waits on ("under way", or "does not say"), or None: it may start work. Read through doing()
                              at most once every KEEP_S, so an ask costs no status read of its own
  yields.until_free(log)   returns once it may work, saying in one line each time what it waits on changes (a server's start)

Run: python supervisor_doing.py (its rig, on hand servers)."""
import collections
import json
import os
import threading
import time
import urllib.error
import urllib.request

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths

STATUS = "http://127.0.0.1:%d/status.json" % paths.SUPERVISOR_PORT    # THE SUPERVISOR'S STATUS, its one address on the machine
WORDS = ("under way", "nothing under way", "no supervisor", "does not say")
HOLDS = ("under way", "does not say")                 # what a yielding instance waits on: a run under way, or a supervisor that does not say whether one is
Doing = collections.namedtuple("Doing", "word what sha since said")
YIELDS = "ORCHARD_YIELDS"                             # the environment's name for it: "1" in an instance that yields (proving.bench), absent in every other
KEEP_S = 5.0                                          # how long one reading of the supervisor answers a yielding instance's asks


def doing(url=STATUS, timeout=5.0):
    """What the supervisor at `url` says it is doing now (Doing). Never raises: a status that cannot be read is 'does not say', in words."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read()
    except urllib.error.URLError as ex:
        if isinstance(ex.reason, ConnectionRefusedError):
            return Doing("no supervisor", None, None, None, "no supervisor answers at %s: no gate, landing or nightly runs" % url)
        return Doing("does not say", None, None, None, "the supervisor at %s does not say what it is doing: %s" % (url, ex.reason))
    except ConnectionRefusedError:
        return Doing("no supervisor", None, None, None, "no supervisor answers at %s: no gate, landing or nightly runs" % url)
    except Exception as ex:
        return Doing("does not say", None, None, None, "the supervisor at %s does not say what it is doing: %s: %s" % (url, type(ex).__name__, ex))
    return _said(body, url)


def written(path=None):
    """What the supervisor says it is doing, from the status it writes on disk (<state>/supervisor/status.json, written at each of its
    rounds as it serves it) - for a process of the supervisor's own (the maker), which reads the file the machine already writes, never a
    poll of its port. No file: 'no supervisor'; never raises."""
    import fileio
    path = paths.STATE / "supervisor" / "status.json" if path is None else path
    try:
        body = fileio.read_text(path).encode("utf-8")
    except FileNotFoundError:
        return Doing("no supervisor", None, None, None, "no supervisor has written its status at %s: no gate, landing or nightly runs" % path)
    except Exception as ex:
        return Doing("does not say", None, None, None, "the supervisor's status at %s cannot be read: %s: %s" % (path, type(ex).__name__, ex))
    return _said(body, path)


def _said(body, url):
    """A status's bytes -> Doing (doing, written)."""
    try:
        code = json.loads(body.decode("utf-8")).get("code")
    except Exception as ex:
        return Doing("does not say", None, None, None, "the supervisor at %s does not say what it is doing: its status is not JSON (%s)" % (url, ex))
    if not isinstance(code, dict) or "under_way" not in code:
        return Doing("does not say", None, None, None, "the supervisor at %s does not say what it is doing: its status has no code.under_way (its code is older than that fact)" % url)
    u = code["under_way"]
    if u is None:
        return Doing("nothing under way", None, None, None, "the supervisor says no gate, landing or nightly runs")
    return Doing("under way", u.get("what"), u.get("sha"), u.get("since"), "the supervisor's %s for %s runs, since %s" % (u.get("what"), (u.get("sha") or "?")[:7], u.get("since")))


class Yield:
    """An instance's yielding to the supervisor's runs: `on` whether it yields (its environment's YIELDS), `read` the reading (doing), kept KEEP_S."""

    def __init__(self, on, read=doing, clock=time.monotonic):
        self.on, self.read, self.clock = bool(on), read, clock
        self._kept = (None, None)
        self._lock = threading.Lock()

    def held(self):
        if not self.on:
            return None
        with self._lock:
            d, t = self._kept
            if t is None or self.clock() - t >= KEEP_S:
                d = self.read()
                self._kept = (d, self.clock())
        return d if d.word in HOLDS else None

    def until_free(self, log=print, sleep=time.sleep):
        said = None
        while True:
            d = self.held()
            if d is None:
                return
            if d.said != said:
                log("waiting: %s - this instance starts no work while one runs" % d.said)
                said = d.said
            sleep(KEEP_S)


yields = Yield(os.environ.get(YIELDS) == "1")        # THIS PROCESS'S: read once, at import


def _selftest():
    import http.server
    import socket
    import threading
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " - %r" % (note,)))

    def served(body):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                b = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, "http://127.0.0.1:%d/status.json" % srv.server_address[1]
    got = {}
    for name, body in (("gate", {"code": {"under_way": {"what": "gate", "sha": "a" * 40, "since": "2026-01-02 03:04:05"}}}),
                       ("none", {"code": {"under_way": None}}), ("old", {"code": {"head": "x"}}), ("junk", b"{half")):
        srv, url = served(body)
        try:
            got[name] = doing(url)
        finally:
            srv.shutdown()
            srv.server_close()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    got["gone"] = doing("http://127.0.0.1:%d/status.json" % free)
    chk("A GATE UNDER WAY is read as what runs, which commit and since when, said in one line",
        got["gate"].word == "under way" and got["gate"].what == "gate" and got["gate"].sha == "a" * 40 and got["gate"].since == "2026-01-02 03:04:05" and "gate for aaaaaaa runs" in got["gate"].said, got["gate"])
    chk("...a supervisor saying none runs is nothing under way", got["none"].word == "nothing under way", got["none"])
    chk("...a supervisor whose status has no code.under_way (its code is older) does not say - never read as nothing", got["old"].word == "does not say" and "older" in got["old"].said, got["old"])
    chk("...a status that is not JSON does not say", got["junk"].word == "does not say" and "not JSON" in got["junk"].said, got["junk"])
    chk("...nothing listening on the port is no supervisor", got["gone"].word == "no supervisor", got["gone"])
    reads, clock = [], [0.0]
    said_now = {"d": got["gate"]}

    def read_():
        reads.append(said_now["d"].word)
        return said_now["d"]
    y = Yield(True, read=read_, clock=lambda: clock[0])
    h1, h2 = y.held(), y.held()
    clock[0] += KEEP_S
    said_now["d"] = got["none"]
    h3 = y.held()
    chk("AN INSTANCE THAT YIELDS waits on a run under way and on a supervisor that does not say, never on nothing under way or no supervisor; "
        "one reading answers its asks for KEEP_S",
        h1 is got["gate"] and h2 is got["gate"] and h3 is None and reads == ["under way", "nothing under way"]
        and [Yield(True, read=lambda d=d: d).held() is d for d in (got["old"], got["junk"])] == [True, True]
        and Yield(True, read=lambda: got["gone"]).held() is None, (reads, h1, h3))
    no_read = []
    chk("...an instance that does not yield never reads the supervisor", Yield(False, read=lambda: no_read.append(1) or got["gate"]).held() is None and no_read == [])
    seq, lines, slept = [got["gate"], got["gate"], got["old"], got["none"]], [], []
    y2 = Yield(True, read=lambda: seq.pop(0), clock=lambda: len(slept) * KEEP_S)
    y2.until_free(log=lines.append, sleep=slept.append)
    chk("...its start waits until it may work, one line each time what it waits on changes", len(slept) == 3 and len(lines) == 2 and "gate for aaaaaaa" in lines[0] and "older" in lines[1], (lines, slept))
    chk("the one address is the supervisor's port's (paths.SUPERVISOR_PORT)", STATUS == "http://127.0.0.1:%d/status.json" % paths.SUPERVISOR_PORT and all(d.word in WORDS for d in got.values()))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
