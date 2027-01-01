"""ANOTHER DEVICE SIGNS IN, ON REAL SOCKETS (library/sign_in.py, app/serve.py's second listener): real releases of this code on free ports under a
state of their own, asked over https as a device asks - one that has not signed in, one that has, and one that claims to be this computer. No
password, no listener; every route of the tables by each asker; a password wrong and right; a silent caller beside one signing in; a landing with a
session and a page's life open; signed out; shut. At the end every file the releases wrote, and every reply they gave, is searched for the password
and the sessions' words. The rig makes its own passwords and says none of them. Its releases can reach nothing past it (app/rig_release.py), and what was
reached of that is held to be nothing.

What one computer cannot show with a real socket - a caller from outside a private network - is shown on the listener with its own judgment of an
address turned (and the judgment itself by library/sign_in.py --selftest).

Then the page such a device holds, beside this computer's (page_rig).

Run: python sign_in_rig.py"""
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path
from urllib.parse import urlencode, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import procs                                          # noqa: E402
import scratch                                        # noqa: E402
import settings                                       # noqa: E402

WALKED = "orchard-page-asker-"                        # the folder a rig makes for the release its page's half walks: its name begins so


def places(home):
    """WHERE THE RELEASE THE RIG WALKS STANDS, every location of it in the one folder the rig made -> {the location's name: its path}."""
    return {"ORCHARD_LOCAL": str(home / "checkout" / ".local"), "ORCHARD_STATE": str(home / "state"), "ORCHARD_DATA": str(home / "data"), "ORCHARD_COMPUTER": str(home / "computer")}


def placeless():
    """This process's environment with no setting and no location in it: what a release of the rig's starts from."""
    return {k: v for k, v in settings.without(os.environ).items() if not k.startswith("ORCHARD_") or k == "ORCHARD_PRIORITY"}


def stand(args):
    """THIS PROCESS STANDS IN THE FOLDER A RIG MADE FOR IT, before anything that reads a location is loaded: `args` the folder and the port its sign-in listens
    on, and every location and setting its environment named dropped for the folder's own. A folder is a rig's when it lies directly in the scratch of a process
    that runs, named as a rig names it - so no checkout's own state is one. Anything else ends the process here, in words."""
    home = Path(args[0]).resolve() if len(args) == 2 and args[1].isdigit() else None
    rig = procs.heard(home.parent.name) if home and home.parent.parent == scratch.HOME and home.name.startswith(WALKED) and home.is_dir() else None
    if rig is None or procs.gone(rig):
        sys.exit("the release of this rig stands only in the folder a running rig made for it, never on a state its environment names: run python sign_in_rig.py, which makes one and starts it")
    kept = placeless()
    os.environ.clear()
    os.environ.update(kept, SIGN_IN_PORT=args[1], **places(home))


SERVER = sys.argv[1:2] == ["--server"]                # this process is the release the page's half walks
if SERVER:
    stand(sys.argv[2:])
import paths                                          # noqa: E402
if not SERVER:
    paths.stand_rig("orchard-sign-in-rig-")
import asker                                          # noqa: E402
import rig_release                                    # noqa: E402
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
    base = placeless()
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
        check("...and a stream opened under it says so and ends at its next beat", until(lambda: life2[-1:] == [None], _srv.LIFE_BEAT_S + 5) and life2[-2].endswith(b"event: signed-out\ndata: {}\n\n"), life2[-2:])
        again = token_in(give(right)[1])
        kept = connected()
        signed_out, token = token, again               # a life opened under the new session
        s3, life3 = life()
        until(lambda: b"retry: 1000" in b"".join(x for x in life3 if x), 10)
        sign_in.close()
        shut = until(lambda: not listens(signed_port), 10)
        left = ended(kept, 10)
        told = until(lambda: life3[-1:] == [None], 10) and b"".join(x for x in life3 if x).endswith(b"event: signed-out\ndata: {}\n\n")
        check("SHUT: the password gone, the port stops listening and the connections on it end, a page's life told so first; the user's own port goes on", again and shut and left == b"" and told and plain(front, "GET", "/saved")[0] == 200, (shut, left, life3[-2:]))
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
        secret = [x.encode() for x in (right, wrong, signed_out, again)]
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


# ---------------------------------------------------------------- the page a device holds ----------
BEAT_S = 2.0                                          # the life's beat on the rig's release: how late a page that asks nothing learns of its session's end

READY = "() => typeof viewStood === 'function' && viewStood() && startOver() && pageRelease().out === 0"
AS_LEFT = """() => { const v = viewOf(); delete v._at; return JSON.stringify([v, draftsOf()]); }"""
NAMED = """() => [...document.querySelectorAll('[data-asks]')].map(el => [el.id || el.tagName.toLowerCase(), el.dataset.asks])"""
PRESS = """async name_ => {                              // every control on the page, each pressed once and each choice of a menu made, until no new one appears
  const done = new Set(), rest = ms => new Promise(r => setTimeout(r, ms)), name = el => el.tagName + "|" + (el.id || (el.closest("[id]") || {}).id + "|" + [...el.attributes].filter(a => a.name.startsWith("data-")).map(a => a.name + "=" + a.value).join(",") + "|" + el.textContent.trim().slice(0, 40));
  const seen = el => el.isConnected && el.getClientRects().length && !el.disabled && !el.closest("#signOut");
  const settled = async () => { await rest(60); for (let i = 0; i < 40 && pageRelease().out; i++) { await rest(50); } };
  const until = performance.now() + 150000, took = []; let mix = null;
  const press = async el => {
    if (el.tagName === "SELECT") { const keep = el.value, all = [...el.options].filter(o => !o.disabled).map(o => o.value); for (const v of all.slice(0, 8).concat(keep)) { if (!el.isConnected) { break; } el.value = v; el.dispatchEvent(new Event("change", { bubbles: true })); await rest(40); } }
    else { el.click(); }
    await settled();
  };
  const shown = pid => { if (DOCK_BTN[pid] && !$(DOCK_BTN[pid]).disabled) { showPane(pid); } };
  for (const pid of Object.keys(DOCK_BTN)) {        // pane by pane: opened, its controls pressed
    if (pid === "chart") { exitStack(); selectedTicker = name_; }
    shown(pid); await settled();
    if (pid === "strategy") { $("strategy").value = "mix:"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); await settled(); took.push("mix: " + !!document.querySelector("#mixEd [data-mact=save]")); mix = !!document.querySelector("#mixEd [data-mact=trade]"); }
    for (let more = true; more && performance.now() < until;) {
      more = false;
      const host = DOCK_EL[pid]();
      for (const el of host ? host.querySelectorAll("button, select, input[type=checkbox]") : []) {
        if (!seen(el) || done.has(name(el))) { continue; }
        done.add(name(el)); took.push(name(el)); more = true;
        await press(el); shown(pid); await settled();
        break;
      }
    }
  }
  for (const el of document.querySelectorAll("#bar button, #watchlist .wchip")) { if (seen(el) && !done.has(name(el))) { done.add(name(el)); took.push(name(el)); await press(el); } }
  return { took, mix, panes: Object.keys(DOCK_BTN), waiterless: pageRelease().waiterless, ms: Math.round(performance.now() - until + 150000) };
}"""


def server():
    """The release the rig walks: this code over a hand world, holding its own port as the user's, its sign-in's listener opened and shut by the code that does."""
    rig_release.shut()
    import serve
    rig_release.stand_in(serve)
    serve.LIFE_BEAT_S = BEAT_S
    with serve._short_world_selftest([]) as (nm, _asks, _days, _filings):
        own = serve._Server(("127.0.0.1", 0), partial(serve.Handler, directory=str(HERE)))
        own.daemon_threads = True
        threading.Thread(target=own.serve_forever, daemon=True).start()
        serve._FRONT["server"] = own
        threading.Thread(target=serve._sign_in_turns, daemon=True).start()
        print("RIG " + json.dumps({"port": own.server_address[1], "name": nm}), flush=True)
        sys.stdin.read()                              # until the rig lets go of it
    os._exit(0)


def stated():
    """-> (every ask of the tables -> who it answers, {ask: the page's words that name it}, the asks the page's code makes of routes that do not answer everyone and nothing names)."""
    import serve
    who = {"%s %s" % (m, r): v.askers for m, t in (("GET", {**serve.MET_FIRST, **serve.READS}), ("POST", serve.WRITES)) for r, v in t.items()}
    code = {f: (HERE / f).read_text(encoding="utf-8") for f in ("index.html", "core.js", "study.js")}
    named = {}
    for f, s in code.items():
        for words in re.findall(r'data-asks="([^"]*)"', s) + [", ".join(re.findall(r'"([^"]*)"', inside)) for inside in re.findall(r"(?<![\w.])answers\(([^)]*)\)", s)]:
            for a in words.split(", "):
                named.setdefault(a, f)
    asked = {r for s in code.values() for r in re.findall(r'["`](/[a-z][a-z./-]*)', s)}
    short = {a for a, w in who.items() if w != asker.A_DEVICE_TOO}
    bare = sorted(r for r in asked if (of := [a for a in short if a.split(" ", 1)[1] == r]) and not any(a in named for a in of))
    return who, named, bare


def walked(args, log, **named):
    """The release the page's half walks, started: `args` what its command line says after --server, `named` what its environment names beside this process's -> the process."""
    return subprocess.Popen([sys.executable, str(HERE / "sign_in_rig.py"), "--server", *args], cwd=str(HERE), env=dict(os.environ, PYTHONIOENCODING="utf-8", **named), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8")


def own_state_rig(check):
    """The release started on a checkout's own state - a stand-in for it, shaped as a machine's: no state named apart, a password standing in it - with no folder
    named, and with that state named as its folder. Each time it ends in words, and the port it was given never listens."""
    own = Path(scratch.folder("orchard-own-state-")) / "checkout" / ".local"
    own.mkdir(parents=True)
    rigs, paths.STATE = paths.STATE, own
    here = asker.machine()
    sign_in.make_certificate(here.names, here.addresses)
    sign_in.set_password(secrets.token_urlsafe(18))
    paths.STATE = rigs
    got = {}
    for what, folder in (("no folder", None), ("its own state as the folder", own)):
        port = free_port()
        with open(own.parent / "release.log", "w+b") as log:
            p = walked([] if folder is None else [str(folder), str(port)], log, ORCHARD_LOCAL=str(own), ORCHARD_STATE="", ORCHARD_DATA=str(own.parent / "data"), ORCHARD_COMPUTER=str(own.parent / "computer"), SIGN_IN_PORT=str(port))
            listened = False
            try:
                until(lambda: p.poll() is not None or listens(port), 60)
                listened = listens(port)
            finally:
                code = p.poll()
                p.stdin.close()                        # a release that stands ends with it
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
                p.stdout.close()
        said = (own.parent / "release.log").read_text(encoding="utf-8", errors="replace")
        got[what] = {"ended": code, "listened": listened, "said": said[-300:]}
    check("THE RELEASE STANDS ONLY IN THE FOLDER THE RIG MADE FOR IT: started on a checkout's own state, with no folder or with that state as its folder, it ends in words and nothing listens",
          all(g["ended"] == 1 and not g["listened"] and g["said"].startswith("the release of this rig stands only in") for g in got.values()), got)


def page_rig():
    """THE PAGE HOLDS WHAT ITS SERVER ANSWERS IT (app/core.js: answers; serve.py: orchard-answers), in a real browser: the page opened as a device that signed
    in, over https, and as this computer at its own address - one release of this code over one hand world. Every control of each is pressed. The device's page
    asks nothing that refuses it and holds no control whose ask is this computer's alone; this computer's holds every one, and no way to sign out. Then each
    way a session ends, and the page signed in again standing as it was left. And the page's code: every ask of it that does not answer everyone is named by
    the control that makes it, and every ask so named is one of the tables'. The release can reach nothing past the rig (server)."""
    from playwright.sync_api import Error as Unanswered, sync_playwright
    fails = []

    def check(name, ok, got=None):
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  got: %.1500r" % (got,)), flush=True)
        if not ok:
            fails.append(name)
    who, named, bare = stated()
    computers = {a for a, w in who.items() if asker.SIGNED_IN not in w}
    unknown = sorted(a for a in named if a not in who)
    check("EVERY ASK THE PAGE'S CONTROLS NAME IS ONE OF THE TABLES', AND EVERY ASK OF THE PAGE'S CODE THAT DOES NOT ANSWER EVERYONE IS NAMED BY WHAT MAKES IT (%d named)" % len(named), not unknown and not bare and len(named) > 5, {"no such ask": unknown, "asked and named by no control": bare})

    own_state_rig(check)
    td = Path(scratch.folder(prefix=WALKED))
    signed_port = free_port()
    paths.STATE = Path(places(td)["ORCHARD_STATE"])    # the command beside the release: the same state
    here, password = asker.machine(), [secrets.token_urlsafe(18)]
    sign_in.make_certificate(here.names, here.addresses)
    sign_in.set_password(password[0])
    log = open(td / "release.log", "w+b")
    release = walked([str(td), str(signed_port)], log)
    at = None
    try:
        for line in release.stdout:
            if line.startswith("RIG "):
                at = json.loads(line[4:])
                break
        if at is None:
            check("the rig's release came up", False, (td / "release.log").read_text(encoding="utf-8", errors="replace")[-1500:])
            return False
        threading.Thread(target=release.stdout.read, daemon=True).start()
        device_at, own_at = "https://localhost:%d/" % signed_port, "http://127.0.0.1:%d/" % at["port"]
        check("the release answers this computer, and another device where it signs in", until(lambda: listens(signed_port), 20))
        with sync_playwright() as pw:
            br = pw.chromium.launch(headless=True)
            try:
                walks = {}

                def give(p):
                    p.fill("input[name=password]", password[0])
                    with p.expect_navigation(url=lambda u: "/index.html" in u, timeout=60000, wait_until="commit"):
                        p.click("button")

                def opened(ctx, url, give_it):
                    p = ctx.new_page()
                    p.rig = {"refused": [], "asked": set(), "errors": []}
                    p.on("response", lambda r: (p.rig["asked"].add("%s %s" % (r.request.method, "/" + r.url.split("/", 3)[3].split("?")[0])), r.status in (401, 403) and p.rig["refused"].append((r.status, r.request.method, r.url.split("/", 3)[3][:80]))))
                    p.on("pageerror", lambda e: p.rig["errors"].append(str(e)[:300]))
                    p.goto(url, timeout=60000)
                    if give_it:
                        give(p)
                        p.rig["asked"].clear()        # the way in is the sign-in's own page's
                    p.wait_for_function(READY, timeout=90000)
                    return p
                for as_, url in (("a device", device_at), ("this computer", own_at)):
                    ctx = br.new_context(ignore_https_errors=True, viewport={"width": 1600, "height": 1000})
                    p = opened(ctx, url, as_ == "a device")
                    first = p.evaluate(NAMED)
                    took = p.evaluate(PRESS, at["name"])
                    bar = p.evaluate("() => { const c = [...document.querySelectorAll('#bar button')].filter(b => b.getClientRects().length); return c[c.length - 1].textContent; }")
                    told = p.evaluate("() => document.querySelector('meta[name=orchard-answers]').content.split(', ')")
                    walks[as_] = dict(p.rig, first=first, named=p.evaluate(NAMED), took=took, bar=bar, mix=took["mix"], told=set(told), at=p)
                dev, own = walks["a device"], walks["this computer"]
                made = lambda w: len(w["took"]["took"])
                pressed = made(dev) > 60 and made(own) > 60 and "mix: true" in dev["took"]["took"] and "mix: true" in own["took"]["took"]
                check("A DEVICE'S PAGE ASKS NOTHING THAT REFUSES IT: every control of it pressed (%d), and no reply was a 401 or a 403" % made(dev), pressed and dev["refused"] == [] and dev["took"]["waiterless"] == [], (dev["refused"][:8], dev["took"], own["took"]))
                check("...and the same walk as this computer (%d) is refused nothing either, and reaches the books, which the device's never asks for" % made(own), own["refused"] == [] and {"GET /books", "POST /ring"} <= own["asked"] and not (dev["asked"] & computers), (own["refused"][:8], sorted(own["asked"]), sorted(dev["asked"] & computers)))
                held = lambda w: {(i, a) for i, asks in w["first"] + w["named"] for a in asks.split(", ")}
                refused = sorted({i for i, a in held(dev) if a not in who or asker.SIGNED_IN not in who[a]})
                check("A DEVICE'S PAGE HOLDS NO CONTROL WHOSE ASK IS THIS COMPUTER'S ALONE: no Books, no Portfolio, no star, no paper book of a mix", refused == [] and not dev["mix"] and not {"portfolio", "books"} & set(dev["took"]["panes"]) and dev["told"] == {a for a, w in who.items() if asker.SIGNED_IN in w}, (refused, dev["mix"], dev["took"]["panes"]))
                source = re.findall(r'<[a-z]+ (?:[^<>]*? )?id="([^"]+)"[^<>]*? data-asks="([^"]+)"', (HERE / "index.html").read_text(encoding="utf-8"))
                mine = sorted(i for i, asks in source if all(asker.OWN in who.get(a, ()) for a in asks.split(", ")))
                lost = sorted(set(mine) - {i for i, _a in own["first"]})
                check("...AND THIS COMPUTER'S HOLDS EVERY ONE OF THEM (%s) and no way to sign out" % ", ".join(mine), len(mine) >= 6 and not lost and own["mix"] and {"portfolio", "books"} <= set(own["took"]["panes"]) and "signOut" not in {i for i, _a in own["first"]}, (lost, own["mix"], own["first"]))
                check("the way out is the last of the top bar's controls on a device, in plain words", dev["bar"] == "Sign out" and own["bar"] != "Sign out", (dev["bar"], own["bar"]))
                check("neither page raised an error of its own", dev["errors"] == [] and own["errors"] == [], (dev["errors"][:5], own["errors"][:5]))
                own["at"].close()

                # EACH WAY A SESSION ENDS, the page left as it stands and come back to
                p = dev["at"]

                def end_it():
                    f = sign_in.home() / "sessions.json"
                    import fileio
                    fileio.write_json(f, {k: dict(s, until=time.time() - 1) for k, s in fileio.read_json(f).items()})

                def another():
                    password[0] = secrets.token_urlsafe(18)
                    sign_in.set_password(password[0])
                ends = (("signed out on the device", lambda: p.click("#signOut button", no_wait_after=True)), ("every device signed out on this computer", sign_in.sign_out_all), ("a new password", another), ("its last day", end_it))

                def leaves(p, secs=20):
                    try:
                        p.wait_for_url(lambda u: urlsplit(u).path == "/sign-in", timeout=secs * 1000)
                        return True
                    except Unanswered:
                        return False
                p.evaluate("t => { showPane('chart'); exitStack(); selectedTicker = t; _saveName.rig = 'a name half typed'; }", at["name"])
                p.wait_for_timeout(700)
                p.reload()                             # the page as it stands from what it kept: what each return is held to
                for what, end in ends:
                    p.wait_for_function(READY, timeout=60000)
                    p.wait_for_timeout(700)
                    before = p.evaluate(AS_LEFT)
                    end()
                    left = leaves(p)
                    give(p)
                    p.wait_for_function(READY, timeout=60000)
                    p.wait_for_timeout(700)
                    after = p.evaluate(AS_LEFT)
                    was, now = json.loads(before), json.loads(after)
                    moved = {k: (was[0].get(k), now[0].get(k)) for k in {*was[0], *now[0]} if was[0].get(k) != now[0].get(k)}
                    check("A SESSION'S END SENDS THE PAGE TO THE SIGN-IN - %s - and signed in again it stands as it was left, its unsaved work with it" % what, left and not moved and was[1] == now[1] and now[0]["selectedTicker"] == at["name"] and now[1]["saveName"].get("rig"), (left, moved, was[1], now[1]))
                # each of the two ways the page is told, alone
                quiet = dev["at"].context.new_page()
                quiet.goto(device_at)
                quiet.wait_for_function(READY, timeout=60000)
                quiet.evaluate("() => { for (let i = 0; i < 10000; i++) { clearInterval(i); } }")      # a page that asks nothing: its life alone tells it
                deaf = dev["at"].context.new_page()
                deaf.add_init_script("window.EventSource = class extends EventTarget { constructor() { super(); this.readyState = 1; } close() {} }; window.EventSource.CLOSED = 2;")     # a page with no life: an ask alone tells it
                deaf.goto(device_at)
                deaf.wait_for_function(READY, timeout=60000)
                stays = deaf.evaluate("location.pathname")
                sign_in.sign_out_all()
                by_life = leaves(quiet)
                deaf.evaluate("() => { fetch('/saved'); }")
                check("...told by its life alone where it asks nothing, and by its first refused ask alone where no life tells it", by_life and leaves(deaf, 3) and stays == "/index.html", (by_life, deaf.url, stays))
                quiet.close()
                deaf.close()
                leaves(p)
                give(p)
                p.wait_for_function(READY, timeout=60000)
                p.wait_for_timeout(700)
                before = p.evaluate(AS_LEFT)
                sign_in.close()
                shut = until(lambda: not listens(signed_port), 10)

                def on_screen():
                    try:
                        return p.evaluate("typeof viewOf") == "function"
                    except Unanswered:
                        return True                    # between two pages: asked again
                gone = until(lambda: not on_screen(), 20)
                sign_in.set_password(password[0])
                until(lambda: listens(signed_port), 20)
                p.goto(device_at)
                give(p)
                p.wait_for_function(READY, timeout=60000)
                p.wait_for_timeout(700)
                after = p.evaluate(AS_LEFT)
                check("SHUT ON THIS COMPUTER: the page leaves the screen with the port, and opened and signed in once it stands again it is as it was left", shut and gone and json.loads(before)[0] == json.loads(after)[0], (shut, gone, before[:600], after[:600]))
                check("...and no page of it was ever shown a refusal it asked for: each 401 was the session's end", all(s == 401 for s, _m, _u in p.rig["refused"]), p.rig["refused"][:8])
            except Unanswered as ex:
                import traceback
                check("the walk went to its end", False, (str(ex)[:600], traceback.format_exc()[-700:]))
            finally:
                br.close()
        said = rig_release.reached(paths.STATE)
        check("THE RELEASE STARTED AND ENDED NOTHING OF THE COMPUTER'S", said and all(s.startswith("route ") for s in said), said[:10])
    finally:
        release.stdin.close()
        try:
            release.wait(10)
        except subprocess.TimeoutExpired:
            release.kill()
            release.wait(10)
        log.close()
    print("ALL PASS" if not fails else "%d FAILED" % len(fails), flush=True)
    return not fails


if __name__ == "__main__":
    if SERVER:
        server()
    oks = [main(), page_rig()]
    sys.exit(0 if all(oks) else 1)
