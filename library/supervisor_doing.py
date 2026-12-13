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

Run: python supervisor_doing.py (its rig, on hand servers)."""
import collections
import json
import urllib.error
import urllib.request

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths

STATUS = "http://127.0.0.1:%d/status.json" % paths.SUPERVISOR_PORT    # THE SUPERVISOR'S STATUS, its one address on the machine
WORDS = ("under way", "nothing under way", "no supervisor", "does not say")
Doing = collections.namedtuple("Doing", "word what sha since said")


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
    chk("the one address is the supervisor's port's (paths.SUPERVISOR_PORT)", STATUS == "http://127.0.0.1:%d/status.json" % paths.SUPERVISOR_PORT and all(d.word in WORDS for d in got.values()))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
