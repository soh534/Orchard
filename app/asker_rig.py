"""WHO ASKS, ON REAL SOCKETS (2026-12-19, library/asker.py): a scratch serve.py and a scratch supervisor status server, each listening on every
address of this computer on a free port, asked as each kind of asker asks them - this computer's own programs through 127.0.0.1, localhost
and the host name (which arrives from the machine's network address), the page's own reads and writes, a top-level navigation from another
site, and the asks another site's page or a rebound name can make - and each refusal seen BEFORE its route runs: the saved work and the
state as they were, the supervisor not marked to restart, its review door not handed anything. Every reply - a page, a JSON answer, an error,
a static file, a refusal - carries the headers that keep it out of another site's frame and page. A malformed request, HEAD and OPTIONS pass
the same door. Rule 4, EVERY CHANGE IS A POST, derived: the routes of serve.py's WRITES (the one table do_POST dispatches from) are read
from its own source, and each is asked as a GET with the words that would make its write - nothing of the saved work or the state changes.

A peer that is not this machine cannot be made with a real socket on one machine: the rule's own table proves it on the function
(library/asker.py --selftest); here a real socket proves the door is handed the connection's true peer, not a header: an ask through the
host name carrying X-Forwarded-For: 127.0.0.1 and X-Orchard-Forwarded is refused, and the server's log names the peer the socket gave.

Run: python asker_rig.py"""
import http.client
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import asker                                          # noqa: E402
import rig_release                                    # noqa: E402
import scratch                                        # noqa: E402
import settings                                       # noqa: E402

FRAME_HEADERS = {"X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin"}


def ask(connect, port, method, path, headers, body=None):
    """One request exactly as given - no header added but those http.client must write (none: Host is given or skipped) -> (status, headers, body)."""
    c = http.client.HTTPConnection(connect, port, timeout=30)
    try:
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in headers.items():
            c.putheader(k, v)
        if body is not None:
            c.putheader("Content-Length", str(len(body)))
        c.endheaders(body)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


def raw(port, data):
    """Bytes as written on the socket, the reply's bytes as read (a malformed request)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=30)
    try:
        s.sendall(data)
        out = b""
        while True:
            got = s.recv(65536)
            if not got:
                break
            out += got
        return out
    finally:
        s.close()


def tree(*roots, but=()):
    """Every file under the roots with its size and moment, but those under `but`: what a write would change."""
    out = {}
    for r in roots:
        for p in Path(r).rglob("*"):
            if p.is_file() and not any(Path(b_) in p.parents for b_ in but):
                st = p.stat()
                out[str(p)] = (st.st_size, st.st_mtime_ns)
    return out


def free_port():
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    fails = []

    def check(name, ok, got=None):
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  got: %r" % (got,)), flush=True)
        if not ok:
            fails.append(name)
    host = socket.gethostname()
    lan = socket.getaddrinfo(host, None, socket.AF_INET)
    lan = [a[4][0] for a in lan if not a[4][0].startswith("127.")]
    check("this computer has a network address its host name reaches (a local ask through the host name arrives from it)", bool(lan), lan)
    td = Path(scratch.folder(prefix="orchard-asker-"))
    state, data, local = td / "state", td / "data", td / "local"
    for d in (state, data, local, td / "app"):
        d.mkdir(parents=True)
    (td / "app" / "launch.bat").write_bytes(b"@exit\r\n")    # the launcher of the release's root: nothing
    port = free_port()
    env = dict(settings.without(os.environ), ORCHARD_LOCAL=str(local), ORCHARD_STATE=str(state), ORCHARD_DATA=str(data), APP_ADDRESS="0.0.0.0",
               PYTHONIOENCODING="utf-8")
    for k in ("ORCHARD_SUP_PID", "ORCHARD_KEPT", "ORCHARD_NOW", "ORCHARD_RING", "ORCHARD_WATCHLIST", "ORCHARD_STRATEGIES", "ORCHARD_LINES", "ORCHARD_BOOKS", "ORCHARD_MIXES"):
        env.pop(k, None)
    log_path = td / "serve.log"
    log = open(log_path, "ab")
    srv = subprocess.Popen(rig_release.command(port, "--worker", "--compute-off"), cwd=str(HERE), env=env, stdout=log, stderr=subprocess.STDOUT)
    sup_http = None
    try:
        deadline = time.time() + 90
        up = False
        while time.time() < deadline and not up:
            try:
                up = ask("127.0.0.1", port, "GET", "/ping", {"Host": "127.0.0.1:%d" % port})[0] == 204
            except OSError:
                time.sleep(0.3)
        check("a scratch serve.py answers on its free port, listening on every address", up, log_path.read_text(encoding="utf-8", errors="replace")[-600:])
        me = "127.0.0.1:%d" % port

        # THIS COMPUTER'S OWN ASKS PASS
        st, h, b = ask("127.0.0.1", port, "GET", "/saved", {"Host": me})
        check("a program here through 127.0.0.1 passes (a JSON reply)", st == 200 and b.startswith(b"{"), (st, b[:120]))
        st_l, _h, _b = ask("127.0.0.1", port, "GET", "/saved", {"Host": "localhost:%d" % port})
        check("...through localhost passes", st_l == 200, st_l)
        st_n, _h, b_n = ask(host, port, "GET", "/saved", {"Host": "%s:%d" % (host, port)})
        check("...through the host name passes (it arrives from %s)" % lan[:1], st_n == 200, (st_n, b_n[:160]))
        st_c, _h, b_c = ask(host, port, "GET", "/saved", {"Host": "%s:%d" % (host.upper(), port)})
        check("...the host name in another case passes", st_c == 200, (st_c, b_c[:160]))
        for a_ in lan:
            st_a = ask(a_, port, "GET", "/saved", {"Host": "%s:%d" % (a_, port)})[0]
            check("...through the network address %s passes" % a_, st_a == 200, st_a)
        page = {"Host": me, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
        check("the page's own read passes", ask("127.0.0.1", port, "GET", "/saved", page)[0] == 200)
        nav = {"Host": me, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Sec-Fetch-User": "?1"}
        st, h, b = ask("127.0.0.1", port, "GET", "/index.html", nav)
        check("A TOP-LEVEL NAVIGATION from another site's link passes: the page's own answer (%d), not the door's" % st, st != 403 and not b.startswith(b"refused"), (st, b[:120]))
        check("...and a page reply carries the frame and embedding headers", all(h.get(k) == v for k, v in FRAME_HEADERS.items()), h)

        # THE HEADERS ON EVERY KIND OF REPLY
        for what, path in (("a JSON reply", "/saved"), ("a static file", "/core.js"), ("an error reply (a file that is not there)", "/no-such-file.js"),
                           ("a route's own refusal", "/members?b=nonsense")):
            st, h, b = ask("127.0.0.1", port, "GET", path, {"Host": me})
            check("%s (%d) carries X-Frame-Options DENY and Cross-Origin-Resource-Policy same-origin" % (what, st), all(h.get(k) == v for k, v in FRAME_HEADERS.items()), (st, h))
        st, h, b = ask("127.0.0.1", port, "POST", "/books/cmd?name=no-such-book&cmd=pause", dict(page, Origin="http://%s" % me), b"")
        check("the page's own write passes the door and reaches its route (where a stand-in says so: app/rig_release.py)", st == 200 and b == b'{"reached": "/books/cmd"}', (st, b[:160]))
        st, h, b = ask("127.0.0.1", port, "POST", "/books/cmd?name=no-such-book&cmd=pause", {"Host": "localhost:%d" % port, "Origin": "http://localhost:%d" % port}, b"")
        check("...and through localhost with its own origin", st == 200 and b == b'{"reached": "/books/cmd"}', (st, b[:160]))

        # WHAT IS REFUSED, BEFORE ITS ROUTE
        time.sleep(1.0)                                # the passing asks' own records (state/logs/asks.jsonl) are written after their replies: settled before the look
        before = tree(state, data, local)
        writes = [("/books/cmd?name=x&cmd=remove", b""), ("/account/cmd?cmd=flatten&ticker=SPY", b""), ("/mixes?do=save&name=asker-rig", b"{}"),
                  ("/saved?do=save&name=asker-rig", b"{}"), ("/admin/relaunch", b""), ("/watchlist?add=SPY", b""), ("/lines?do=delete&key=x", b""),
                  ("/books/new?name=asker-rig&capital=1000", b""), ("/landing?do=leave", b"")]
        refused = [
            ("another site's Origin", {"Host": me, "Origin": "https://evil.example"}, "origin"),
            ("Origin null", {"Host": me, "Origin": "null"}, "origin"),
            ("this machine's other port as Origin", {"Host": me, "Origin": "http://127.0.0.1:%d" % (port + 1)}, "origin"),
            ("Sec-Fetch-Site cross-site, no Origin", {"Host": me, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "empty"}, "site"),
            ("a POST navigation from another site (a form)", {"Host": me, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}, "site"),
            ("Sec-Fetch-Site same-site (another port's page)", {"Host": me, "Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}, "site"),
            ("a rebound name (DNS rebinding: Host another site's)", {"Host": "evil.example:%d" % port}, "host"),
            ("this machine at another port in Host", {"Host": "127.0.0.1:%d" % (port + 1)}, "host"),
        ]
        for what, hd, rule in refused:
            got = []
            for path, body in writes:
                st, h, b = ask("127.0.0.1", port, "POST", path, hd, body)
                got.append((path.split("?")[0], st, b[:60], all(h.get(k) == v for k, v in FRAME_HEADERS.items())))
            check("%s: every write (%s) refused 403 in plain words, with the frame headers" % (what, ", ".join(sorted({g[0] for g in got}))),
                  all(g[1] == 403 and g[2].startswith(b"refused: ") and g[3] for g in got), [g for g in got if not (g[1] == 403 and g[3])])
        check("...and NOTHING WAS WRITTEN: the saved work, the state and the data as they were", tree(state, data, local) == before,
              sorted(set(tree(state, data, local).items()) ^ set(before.items()))[:6])
        st, h, b = ask("127.0.0.1", port, "GET", "/portfolio", {"Host": "evil.example:%d" % port})
        check("a rebound name cannot read the account (GET /portfolio)", st == 403, (st, b[:120]))
        st, h, b = ask("127.0.0.1", port, "GET", "/saved", {"Host": me, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "script"})
        check("another site's script tag cannot load a reply", st == 403, st)
        st, h, b = ask("127.0.0.1", port, "GET", "/index.html", {"Host": me, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"})
        check("another site's frame of the page is refused", st == 403, st)
        st, h, b = ask("127.0.0.1", port, "HEAD", "/index.html", {"Host": "evil.example:%d" % port})
        check("HEAD passes the same door (refused, no body)", st == 403 and b == b"", (st, b))
        st, h, b = ask("127.0.0.1", port, "OPTIONS", "/saved", {"Host": me, "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        check("OPTIONS (a preflight) passes the same door: refused", st == 403, st)
        out = raw(port, b"GET /<script>evil</script> HTTP/1.1\r\nHost: %s\r\n" % me.encode() + b"".join(b"X-%d: 1\r\n" % i for i in range(120)) + b"\r\n")
        check("a malformed request (too many headers) is answered by the server's own 431 carrying the frame headers, its page never holding the request's words - no route", out.startswith(b"HTTP/1.") and b" 431 " in out[:20]
              and b"X-Frame-Options: DENY" in out and b"evil" not in out and b"script" not in out, out[:400])
        out = raw(port, b"GARBAGE<b>evil</b>\r\n\r\n")
        check("a request line that is no request at all is answered with no word of it", b"evil" not in out and b"GARBAGE" not in out and out != b"", out[:300])
        st, h, b = ask("127.0.0.1", port, "GET", "/saved", {"Host": "evil.example:%d" % port, "X-Forwarded-For": "<b>evil</b>"})
        check("a refusal never echoes the request's own words", b"evil" not in b and h.get("Content-Type", "").startswith("text/plain"), b)

        # THE PEER IS THE SOCKET'S: asked at the network address itself, never by a name the system may resolve to another address of this computer
        for _ in range(3):
            st, h, b = ask(lan[0], port, "POST", "/books/cmd?name=x&cmd=remove", {"Host": "%s:%d" % (host, port), "Origin": "https://evil.example",
                                                                              "X-Forwarded-For": "127.0.0.1", "X-Orchard-Forwarded": "1"}, b"")
        named, deadline = [], time.time() + 30
        while not named and time.time() < deadline:          # a refusal's line is written after its reply: looked for until it stands
            time.sleep(0.5)
            lines = [ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if "[wire] refused" in ln]
            named = [ln for ln in lines if "from %s by the origin rule" % lan[0] in ln]
        check("THE DOOR IS HANDED THE SOCKET'S PEER, NOT A HEADER: the refusal of an ask at %s names it, the address it came from, whatever X-Forwarded-For says" % lan[0],
              st == 403 and len(named) == 1, (st, lines))
        check("A REFUSAL IS SAID ONCE: one line in the wire log per peer and rule, however many were refused", len([ln for ln in lines if "from 127.0.0.1 by the origin rule" in ln]) == 1
              and len([ln for ln in lines if "from 127.0.0.1 by the host rule" in ln]) == 1, lines)

        # EVERY CHANGE IS A POST: each route of serve.py's WRITES (the table do_POST dispatches from), asked as a GET with its write's words, changes nothing
        import ast
        tree_src = ast.parse((HERE / "serve.py").read_text(encoding="utf-8"))
        table = next(st.value for st in tree_src.body if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WRITES" for t in st.targets))
        routes = sorted(k.value for k in table.keys)
        check("the routes of serve.py's WRITES, read from its source, hold every write the page makes", {"/saved", "/mixes", "/books/cmd", "/account/cmd", "/admin/relaunch", "/watchlist", "/lines", "/books/new", "/landing", "/ring", "/bye", "/cancel"} <= set(routes), routes)
        words = "do=save&name=asker-rig&key=asker-rig&add=SPY&remove=SPY&cmd=remove&ticker=SPY&capital=1000&machine=m&browser=b&page=p&job=asker-rig"
        time.sleep(1.0)
        before = tree(state, data, local, but=[state / "logs"])     # an ask that passes is recorded among the asks (its log): the record of an ask, not a change it made
        answered = []
        for r in routes:
            st, h, b = ask("127.0.0.1", port, "GET", "%s?%s" % (r, words), {"Host": me})
            answered.append((r, st))
        for r in ("/landing?do=leave", "/admin/relaunch", "/bye"):
            answered.append((r, ask("127.0.0.1", port, "GET", r, {"Host": me})[0]))
        alive = ask("127.0.0.1", port, "GET", "/ping", {"Host": me})[0] == 204
        check("NO ROUTE THAT CHANGES ANYTHING ANSWERS A GET: each of %d write routes asked as a GET with its write's words - the saved work, the state and the data as they were, and the server still on its port" % len(routes),
              tree(state, data, local, but=[state / "logs"]) == before and alive, (answered, sorted(set(tree(state, data, local, but=[state / "logs"]).items()) ^ set(before.items()))[:6]))

        # THE SUPERVISOR'S STATUS SERVER: the same door
        sys.path.insert(0, str(HERE))
        import supervisor as S

        class _Log:
            def __init__(self):
                self.lines = []

            def write(self, s):
                self.lines.append(s)

        class _Code:
            versions = None

            def __init__(self):
                self.handed = []

            def take_review(self, handed):
                self.handed.append(handed)
                return {"taken": True}

        class _Sup:
            pass
        sup = _Sup()
        sup.port, sup.live, sup.lock, sup.status, sup.log, sup.reload, sup.code = 0, td, threading.Lock(), {"code": {}}, _Log(), None, _Code()
        (td / ".env").write_text("APP_ADDRESS=0.0.0.0\n", encoding="utf-8")
        sport = S.Supervisor.serve_http(sup)
        sup_http = sup.http
        sme = "127.0.0.1:%d" % sport
        st, h, b = ask("127.0.0.1", sport, "GET", "/status.json", {"Host": sme})
        check("the supervisor's status through 127.0.0.1 passes, with the frame headers", st == 200 and all(h.get(k) == v for k, v in FRAME_HEADERS.items()), (st, h))
        st = ask(host, sport, "GET", "/status.json", {"Host": "%s:%d" % (host, sport)})[0]
        check("...through the host name passes", st == 200, st)
        st, h, b = ask("127.0.0.1", sport, "GET", "/", {"Host": sme})
        check("...its page carries the frame headers", st == 200 and h.get("X-Frame-Options") == "DENY", h)
        st, h, b = ask("127.0.0.1", sport, "GET", "/nope", {"Host": sme})
        check("...its not-found carries them too", st == 404 and h.get("Cross-Origin-Resource-Policy") == "same-origin", h)
        check("a rebound name cannot read the supervisor's status or logs", ask("127.0.0.1", sport, "GET", "/status.json", {"Host": "evil.example:%d" % sport})[0] == 403
              and ask("127.0.0.1", sport, "GET", "/log/supervisor", {"Host": "evil.example:%d" % sport})[0] == 403)
        for what, hd in (("another site's Origin", {"Host": sme, "Origin": "https://evil.example"}), ("Sec-Fetch-Site cross-site", {"Host": sme, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "empty"}),
                         ("a rebound name", {"Host": "evil.example:%d" % sport})):
            got = [ask("127.0.0.1", sport, "POST", p, hd, b"{}")[0] for p in ("/restart", "/retry-landing", "/review")]
            check("%s: /restart, /retry-landing, /review refused 403 before their route - no restart marked, nothing handed the review door" % what,
                  got == [403, 403, 403] and sup.reload is None and sup.code.handed == [], (got, sup.reload, sup.code.handed))
        check("...and the supervisor's log holds one line per peer and rule", len([ln for ln in sup.log.lines if "by the origin rule" in ln]) == 1, sup.log.lines)
        st = ask("127.0.0.1", sport, "POST", "/restart", {"Host": sme}, b"")[0]
        check("a program here asking /restart passes and marks it (the route runs when the door lets it)", st == 200 and sup.reload is not None, (st, sup.reload))
    finally:
        if sup_http is not None:
            sup_http.shutdown()
            sup_http.server_close()
        srv.kill()
        srv.wait(timeout=30)
        log.close()
    print("RESULT:", "ALL PASS" if not fails else "FAIL: " + ", ".join(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
