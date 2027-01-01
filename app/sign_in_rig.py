"""ANOTHER DEVICE SIGNS IN, ON REAL SOCKETS (library/sign_in.py, app/serve.py's second listener): real releases of this code on free ports under a
state of their own, asked over https as a device asks - one that has not signed in, one that has, and one that claims to be this computer. No
password, no listener; every route of the tables by each asker; a password wrong and right; a silent caller beside one signing in; a landing with a
session and a page's life open; signed out; shut. At the end every file the releases wrote, and every reply they gave, is searched for the password
and the sessions' words. The rig makes its own passwords and says none of them. Its releases can reach nothing past it (app/rig_release.py), and what was
reached of that is held to be nothing.

What one computer cannot show with a real socket - a caller from outside a private network - is shown on the listener with its own judgment of an
address turned (and the judgment itself by library/sign_in.py --selftest).

Run: python sign_in_rig.py"""
import http.client
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths                                          # noqa: E402
paths.stand_rig("orchard-sign-in-rig-")
import asker                                          # noqa: E402
import rig_release                                    # noqa: E402
import scratch                                        # noqa: E402
import settings                                       # noqa: E402
import sign_in                                        # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def until(true, secs):
    end = time.time() + secs
    while time.time() < end:
        try:
            if true():
                return True
        except OSError:
            pass
        time.sleep(0.05)
    return False


def listens(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return True
    except OSError:
        return False


def ended(s, secs):
    """What a connection says within `secs`: b"" when it is ended, its bytes, or None when it stands and says nothing."""
    s.settimeout(secs)
    try:
        return s.recv(10)
    except TimeoutError:
        return None
    except OSError:
        return b""


class Over(Exception):
    """What the rest of the walk stands on is not there: its FAIL is said already."""


PATIENCE = 30                                         # how long the rig waits for one answer


def main():
    fails, heard, started = [], [], []
    sys.addaudithook(lambda event, args: started.append(str(args[1])) if event == "subprocess.Popen" else None)

    def check(name, ok, got=None):
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  got: %.900r" % (got,)), flush=True)
        if not ok:
            fails.append(name)
    td = Path(scratch.folder(prefix="orchard-sign-in-releases-"))
    state, data, local = td / "state", td / "data", td / "local"
    for d in (state, data, local, td / "app"):
        d.mkdir(parents=True)
    (td / "app" / "launch.bat").write_bytes(b"@exit\r\n")    # the launcher of the releases' root: nothing
    paths.STATE = state                                # the command beside the releases: the same state
    front, signed_port = free_port(), free_port()
    base = {k: v for k, v in settings.without(os.environ).items() if not k.startswith("ORCHARD_") or k == "ORCHARD_PRIORITY"}
    base.update(ORCHARD_LOCAL=str(local), ORCHARD_STATE=str(state), ORCHARD_DATA=str(data), ORCHARD_COMPUTER=str(td / "computer"), SIGN_IN_PORT=str(signed_port), PYTHONIOENCODING="utf-8")
    os.environ["SIGN_IN_PORT"] = str(signed_port)
    procs_ = []

    def release(name, *more):
        port = free_port()
        log = open(td / (name + ".log"), "ab")
        procs_.append(subprocess.Popen(rig_release.command(port, "--worker", *more), cwd=str(HERE), env=base, stdout=log, stderr=subprocess.STDOUT))
        return port, procs_[-1]

    def plain(port, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            c.request(method, path, body)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def trust():
        return ssl.create_default_context(cafile=str(sign_in.home() / "certificate.pem"))

    def connected(at="127.0.0.1"):
        s = socket.create_connection((at, signed_port), timeout=PATIENCE)
        return trust().wrap_socket(s, server_hostname="localhost")

    def ask(method, path, token=None, body=None, **words):
        """One ask over https as a browser makes it, on a connection of its own -> (status, headers, body); status 0, why in the body: no answer."""
        c = http.client.HTTPConnection("localhost", signed_port)
        try:
            c.sock = connected()
            hd = dict({"Host": "localhost:%d" % signed_port}, **{k.replace("_", "-"): v for k, v in words.items()})
            if token:
                hd["Cookie"] = "%s=%s" % (sign_in.COOKIE, token)
            c.request(method, path, b"" if body is None and method == "POST" else body, hd)
            r = c.getresponse()
            out = r.status, r.headers, r.read() if r.headers.get("Content-Length") else b""   # a stream, a life's, has no end to wait for
            heard.append(str(out[1]).encode() + out[2])
            return out
        except (OSError, http.client.HTTPException) as ex:
            return 0, http.client.HTTPMessage(), repr(ex).encode()
        finally:
            c.close()

    def give(password, **words):
        return ask("POST", "/sign-in", body=urlencode({"password": password}).encode(), **dict({"Content_Type": "application/x-www-form-urlencoded", "Origin": "https://localhost:%d" % signed_port, "Sec_Fetch_Site": "same-origin"}, **words))

    def token_in(headers):
        got = (headers.get("Set-Cookie") or "").split(";")[0].partition("=")
        return got[2] if got[0] == sign_in.COOKIE else None

    def raw(words, token=None):
        out = b""
        try:
            with connected() as s:
                s.sendall(words)
                while True:
                    got = s.recv(65536)
                    if not got:
                        break
                    out += got
        except OSError:
            pass
        return out
    right, wrong = secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    try:
        port_a, a = release("a", "--front", str(front))
        up = until(lambda: plain(front, "GET", "/ping")[0] == 204, 120)
        time.sleep(3)
        check("NO PASSWORD, NO LISTENER: a release holding the user's port, and nothing at the sign-in's", up and not listens(signed_port), (up, (td / "a.log").read_text(encoding="utf-8", errors="replace")[-800:]))
        here = asker.machine()
        sign_in.make_certificate(here.names, here.addresses)
        sign_in.set_password(right)
        check("a password set, the listener is there within a moment, with nothing restarted", until(lambda: listens(signed_port), 10), (td / "a.log").read_text(encoding="utf-8", errors="replace")[-800:])

        # ONE WHO HAS NOT SIGNED IN
        st, h, b = ask("GET", "/")
        check("the app's address opens the sign-in", (st, h.get("Location")) == (303, "/sign-in"), (st, h.items()))
        st, h, b = ask("GET", "/sign-in")
        check("the sign-in is a page of its own: a password asked, no script, kept by nobody", st == 200 and b"type=password" in b and b"<script" not in b and h.get("Cache-Control") == "no-store" and "default-src 'none'" in h.get("Content-Security-Policy", ""), (st, h.items()))
        import serve as _srv
        stated = [("GET", r_, v_.askers) for r_, v_ in {**_srv.READS, **_srv.MET_FIRST}.items()] + [("POST", r_, v_.askers) for r_, v_ in _srv.WRITES.items()]
        forged = {asker.FOR: asker.OWN, asker.HOP: repr(time.time()), asker.MACHINE: "1", "X-Forwarded-For": "127.0.0.1"}
        wrongs = []
        for method, r_, askers in stated:
            if r_ == "/sign-in":
                continue
            for words in ({}, forged):
                st, h, b = ask(method, r_, **words)
                if not (st == 401 or st == 303 and r_ in ("/", "/index.html") and method == "GET"):
                    wrongs.append((method, r_, bool(words), st))
        check("A STRANGER IS GIVEN THE SIGN-IN AND NOTHING ELSE: every route of the tables (%d), as asked and with every word of this computer's forged" % len(stated), not wrongs, wrongs[:8])
        odd = [(m, p_, ask(m, p_)[0]) for m, p_ in (("GET", "/core.js"), ("GET", "/serve.py"), ("GET", "/saved/"), ("HEAD", "/index.html"), ("HEAD", "/core.js"), ("OPTIONS", "/saved"), ("PUT", "/saved"), ("POST", "/"), ("POST", "/nothing"))]
        check("...no file of the folder, no name near a route's, no other method", all(s_ in (401, 501) for _m, _p, s_ in odd), odd)
        st, h, b = give(wrong)
        check("a wrong password: 401, the page again, no session, and not what was wrong", st == 401 and b"That did not sign you in." in b and h.get("Set-Cookie") is None, (st, h.items()))
        refused = [give(right, Origin="http://localhost:%d" % signed_port)[0], give(right, Origin="https://evil.example")[0], give(right, Sec_Fetch_Site="cross-site")[0], give(right, Host="evil.example:%d" % signed_port)[0]]
        check("the right password from another site's page, from this port over http, or by another name, is refused before it is judged", refused == [403] * 4, refused)
        long = ask("POST", "/sign-in", body=b"password=" + b"x" * 5000)[0]
        bare = [raw(b"POST /sign-in HTTP/1.1\r\nHost: localhost:%d\r\n%s\r\n" % (signed_port, more))[:12] for more in (b"", b"Transfer-Encoding: chunked\r\n", b"Content-Length: 3\r\nContent-Length: 4\r\n", b"Content-Length: +3\r\n")]
        check("a body longer than a password is not read; one whose length is not said plainly is refused", long == 413 and bare == [b"HTTP/1.1 411"] * 4, (long, bare))
        s = socket.create_connection(("127.0.0.1", signed_port), timeout=30)
        s.sendall(b"GET / HTTP/1.1\r\nHost: localhost:%d\r\n\r\n" % signed_port)
        try:
            over_http = s.recv(4096)
        except OSError:
            over_http = b""
        s.close()
        check("over http the port says nothing of Orchard", b"HTTP/" not in over_http and b"Orchard" not in over_http, over_http)

        # SIGNED IN, WITH A SILENT CROWD BESIDE
        crowd = [socket.create_connection(("127.0.0.1", signed_port), timeout=30) for _ in range(12)]
        t0 = time.time()
        st, h, b = give(right)
        token = token_in(h)
        check("THE RIGHT PASSWORD SIGNS THE DEVICE IN, while a dozen callers that say nothing hold connections: the app, and a cookie for this host alone", (st, h.get("Location")) == (303, "/") and token and "HttpOnly" in h["Set-Cookie"] and "Secure" in h["Set-Cookie"] and time.time() - t0 < 5, (st, round(time.time() - t0, 1), b[:200] if not st else None))
        for c_ in crowd:
            c_.close()
        if not token:
            raise Over()
        wrongs = []
        for method, r_, askers in stated:
            if r_ in ("/life", "/sign-out"):
                continue
            for words in ({}, forged):
                st, h, b = ask(method, r_ + ("" if r_ == "/" else "?name=sign-in-rig&key=sign-in-rig"), token=token, **words)
                may = asker.SIGNED_IN in askers
                if (st in (401, 403)) == may and not (r_ == "/sign-in" and method == "GET" and st == 303):
                    wrongs.append((method, r_, bool(words), st))
        check("A SIGNED-IN DEVICE REACHES WHAT THE TABLES SAY IT MAY AND NOTHING ELSE, whatever it claims: the account, the books and the machine's own are refused", not wrongs, wrongs[:8])
        first = rig_release.reached(state)
        here_ = plain(front, "POST", "/admin/relaunch")
        check("NEITHER WALK REACHED WHAT ACTS ON THE COMPUTER: no write of this computer's own, no process started or ended - and the same watch sees this computer's own ask for the relaunch, which a stand-in answers",
              first == [] and here_[0] == 200 and rig_release.reached(state) == ["route /admin/relaunch"], (first[:12], here_, rig_release.reached(state)[-3:]))
        st, h, b = ask("GET", "/index.html?v=1", token=token)
        check("...the page is served to it, and its script", st == 200 and ask("GET", "/core.js", token=token)[0] == 200 and ask("GET", "/serve.py", token=token)[0] == 403, st)
        through = [(r_, ask("GET", r_, token=token)[0], plain(front, "GET", r_)[0]) for r_ in ("/derive?n=5", "/setups")]
        check("...and what a compute child answers comes back to it as it does to this computer", all(d_ == o_ for _r, d_, o_ in through), through)
        check("the sign-in opened by one signed in is the app; a false session is a stranger's", (lambda g: (g[0], g[1].get("Location")))(ask("GET", "/sign-in", token=token)) == (303, "/") and ask("GET", "/saved", token=token + "x")[0] == 401)
        own = plain(front, "GET", "/sign-in")[0]
        check("this computer, at its own address, is asked for no password and has no sign-in to open", own == 403 and plain(front, "GET", "/saved")[0] == 200, own)

        # A REAL BROWSER
        from playwright.sync_api import Error as Unanswered, sync_playwright
        asked_at = said_wrong = own_ask = why = None
        seen_by_script, none = sign_in.COOKIE, []
        with sync_playwright() as pw:
            br = pw.chromium.launch(headless=True)
            try:
                ctx = br.new_context(ignore_https_errors=True)     # the certificate's one warning, passed by the person
                p = ctx.new_page()
                p.goto("https://localhost:%d/" % signed_port, timeout=60000)
                asked_at = p.url
                p.fill("input[name=password]", wrong)
                p.click("button")
                p.wait_for_selector("[role=alert]", timeout=20000)
                said_wrong = p.inner_text("[role=alert]")
                p.fill("input[name=password]", right)
                with p.expect_navigation(url=lambda u: "/index.html" in u, timeout=60000, wait_until="commit"):
                    p.click("button")
                seen_by_script = p.evaluate("document.cookie")
                own_ask = p.evaluate("fetch('/saved').then(r => r.status)")
                none = [p.evaluate("r => fetch(r).then(x => x.status)", r_) for r_ in ("/portfolio", "/books")]
            except Unanswered as ex:
                why = str(ex)[:300]
            finally:
                br.close()
        check("IN A BROWSER: the address asks for the password, says when it was not it, and given it opens the app, whose asks are answered; no script sees the session, and the account and the books are not there",
              why is None and asked_at.endswith("/sign-in") and said_wrong == "That did not sign you in." and sign_in.COOKIE not in seen_by_script and own_ask == 200 and none == [403, 403], (asked_at, said_wrong, own_ask, none, why))

        # A LANDING WITH A SESSION AND A LIFE OPEN
        import landing
        page = landing._landing(port_a, "do=page")["page"]

        def life(at=None):
            try:
                s_ = connected()
            except OSError:
                return socket.socket(), [None]
            s_.sendall(("GET /life?orchard_page=%s HTTP/1.1\r\nHost: localhost:%d\r\nCookie: %s=%s\r\n\r\n" % (page, signed_port, sign_in.COOKIE, token)).encode())
            got, stop = [], threading.Event()

            def read():
                try:
                    while not stop.is_set():
                        x = s_.recv(65536)
                        if not x:
                            break
                        got.append(x)
                except OSError:
                    pass
                got.append(None)
            threading.Thread(target=read, daemon=True).start()
            return s_, got
        s1, life1 = life()
        opened = until(lambda: b"retry: 1000" in b"".join(x for x in life1 if x), 10)
        port_b, b_proc = release("b")
        ready = until(lambda: plain(port_b, "GET", "/ping")[0] == 204, 120)
        asked, stop = [], threading.Event()

        def hammer():
            while not stop.is_set():
                got = ask("GET", "/ping", token=token)
                asked.append(got[0] or got[2][:120])
        th = threading.Thread(target=hammer, daemon=True)
        th.start()
        landing.hand_over(port_a, port_b, front)
        landing.leave(port_a)
        moved = until(lambda: b"event: move" in b"".join(x for x in life1 if x), 10)
        s1.close()
        gone = until(lambda: a.poll() is not None, 60)
        n_ = len(asked)
        until(lambda: len(asked) > n_ + 3, PATIENCE)
        stop.set()
        th.join(PATIENCE + 5)
        check("A LANDING IS NOT NOTICED ON THE DEVICE: the listener handed over with the user's port - every ask made through it answered, the session standing, the life told to move, the old release gone",
              opened and ready and moved and gone and len(asked) > 5 and set(asked) == {204}, (opened, ready, moved, gone, [x for x in asked if x != 204][:4], (td / "b.log").read_text(encoding="utf-8", errors="replace")[-500:]))
        if set(asked) != {204}:
            raise Over()

        # OUT, AND SHUT
        s2, life2 = life()
        until(lambda: b"retry: 1000" in b"".join(x for x in life2 if x), 10)
        st, h, b = ask("POST", "/sign-out", token=token)
        check("signed out: the cookie is taken back, the session stands nowhere", (st, h.get("Location")) == (303, "/sign-in") and "Max-Age=0" in (h.get("Set-Cookie") or "") and ask("GET", "/saved", token=token)[0] == 401, (st, h.items()))
        check("...and a stream opened under it ends at its next beat", until(lambda: life2[-1:] == [None], _srv.LIFE_BEAT_S + 5), life2[-2:])
        again = token_in(give(right)[1])
        kept = connected()
        sign_in.close()
        shut = until(lambda: not listens(signed_port), 10)
        left = ended(kept, 10)
        check("SHUT: the password gone, the port stops listening and the connections on it end; the user's own port goes on", again and shut and left == b"" and plain(front, "GET", "/saved")[0] == 200, (shut, left))
        b_proc.kill()
        b_proc.wait(10)

        # THE LISTENER'S OWN JUDGMENT, IN THIS PROCESS
        sign_in.set_password(right)
        srv = _srv._SignInServer(("127.0.0.1", 0), partial(_srv.Handler, directory=str(HERE)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        was_peer, was_unknown = sign_in.is_peer, _srv.UNKNOWN_S
        try:
            sign_in.is_peer = lambda a_: False
            s = socket.create_connection(srv.server_address, timeout=10)
            outside = ended(s, 5)
            s.close()
            sign_in.is_peer = was_peer
            crowd = [socket.create_connection(srv.server_address, timeout=10) for _ in range(_srv.UNKNOWN_MOST)]
            full = until(lambda: len(srv.unknown) == _srv.UNKNOWN_MOST, 10)
            s = socket.create_connection(srv.server_address, timeout=10)
            over = ended(s, 5)
            s.close()
            emptied = until(lambda: not srv.unknown, _srv.HANDSHAKE_S + 5)
            _srv.UNKNOWN_S = 1.0
            quiet, talker = [trust().wrap_socket(socket.create_connection(srv.server_address, timeout=10), server_hostname="localhost") for _ in range(2)]
            t0 = time.time()

            def over_soon():
                srv.turn()
                if time.time() - t0 < 6:
                    try:
                        talker.sendall(b"G")           # a request never finished, a letter at a time
                    except OSError:
                        pass
                return not srv.unknown
            emptied = (emptied, until(over_soon, 5))
            for c_ in (quiet, talker):
                c_.close()
            check("a caller from no private network is closed without a byte; those who have not signed in are so many and no more, and are let go in their time", outside == b"" and full and over == b"" and emptied == (True, True), (outside, full, over, emptied))
            for c_ in crowd:
                c_.close()
        finally:
            sign_in.is_peer, _srv.UNKNOWN_S = was_peer, was_unknown
            srv.shutdown()
            srv.socket.close()
        one, two = socket.socketpair()
        ends = {}
        th = threading.Thread(target=lambda: ends.update(server=sign_in.context().wrap_socket(one, server_side=True)), daemon=True)
        th.start()
        client = trust().wrap_socket(two, server_hostname="localhost")
        th.join(10)
        client.sendall(b"GET /x HTTP/1.1\r\n\r\n")
        ends["server"].recv(4096)
        waits = _srv._client_gone(ends["server"])
        taken, real_recv = [], ends["server"].recv
        ends["server"].recv = lambda *a_: (taken.append(a_), real_recv(*a_))[1]     # a look may not read: what it takes is gone, and a look without taking (MSG_PEEK) is refused over TLS
        client.sendall(b"more")
        until(lambda: _srv._client_gone(ends["server"]), 10)
        looked = list(taken)
        check("...AND THE LOOK READS NOTHING OF THE CONNECTION: what came over TLS while it was looked at is there still, and nothing was asked of it that TLS refuses", looked == [] and real_recv(10) == b"more", looked[:3])
        client.close()
        check("OVER TLS A PAGE THAT WAITS IS NOT A PAGE THAT WENT: its ask is not dropped while it is answered, and is once it closes", waits is False and until(lambda: _srv._client_gone(ends["server"]), 10), waits)
        ends["server"].close()

        # WHAT WAS SAID AND WRITTEN
        secret = [x.encode() for x in (right, wrong, token, again)]
        files = [p for p in td.rglob("*") if p.is_file()]
        told = [str(p.relative_to(td)) for p in files if any(x in p.read_bytes() for x in secret)]
        in_replies = [x[:120] for x in heard if any(y in x for y in secret[:2])]
        check("THE PASSWORD IS IN NO FILE AND NO REPLY, nor a session's word in any file (%d files, %d replies searched)" % (len(files), len(heard)), len(files) > 5 and not told and not in_replies, (told, len(in_replies)))
        others = [x for x in started if not any(w in x for w in ("rig_release.py", "openssl", "playwright", "git"))]
        check("THE RIG STARTED ITS OWN ALONE: its releases, its browser, the certificate's maker - and its releases started and ended nothing of the computer's, to the end", others == [] and rig_release.reached(state) == ["route /admin/relaunch"], (others, rig_release.reached(state)))
    except Over:
        pass
    except Exception as ex:
        import traceback
        check("the walk went to its end", False, (repr(ex)[:300], traceback.format_exc()[-500:]))
    finally:
        for p in procs_:
            if p.poll() is None:
                p.kill()
                p.wait(10)
    print("ALL PASS" if not fails else "%d FAILED" % len(fails), flush=True)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
