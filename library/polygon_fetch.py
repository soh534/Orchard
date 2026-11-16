"""The Polygon HTTP helper: the API key (from ../.env, never printed) and one authenticated GET.

Every Polygon reader in the repo goes through these two — the market's daily bars via ingest.py (the
day store), the live snapshot / IPO calendar / dividends in viz/serve.py, EPS in viz/fundq.py. The
per-ticker aggs cache this module used to fill (`.local/cache/aggs`) is retired: the day store holds
the whole market per session, and every name's history is a column of it.

THE VENDOR'S CONNECTIONS ARE KEPT. An ask is one round trip on a connection already open to the vendor; a fresh one costs a TCP connect
and a TLS handshake before the ask is sent (0.36 s of a 0.5 s ask, measured). Every ask takes one of the host's idle kept connections, or
opens one when every kept one is in use, and puts it back once its reply is read whole - so as many stay open as the askers used at once,
and no count of them is set anywhere. A kept connection the vendor dropped while it sat idle fails at its next ask: it is set aside and the
ask goes on as if there were none.

Run: python polygon_fetch.py (the rig: a local server counting its connections).
"""

import fileio
import gzip
import http.client
import io
import json
import select
import threading
import time
import urllib.error
import os
from pathlib import Path
from urllib.parse import urlsplit
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent


def key_in(env_file):
    """THE POLYGON KEY IN AN .env FILE (2026-10-03, one reader): its value, or None when the file or the line is not there."""
    f = Path(env_file)
    if not f.exists():
        return None
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.startswith("POLYGON_API_KEY="):
            return line.split("=", 1)[1].strip()
    return None


def key():
    """THE POLYGON KEY THIS PROCESS USES: its own environment first (the gate's suite runs in a worktree that has no .env - the
    supervisor hands the key down), else the checkout's .env; neither = an error naming both."""
    if os.environ.get("POLYGON_API_KEY"):
        return os.environ["POLYGON_API_KEY"].strip()
    k = key_in(ROOT / ".env")
    if k is None:
        raise RuntimeError("no POLYGON_API_KEY in the environment and none in %s" % (ROOT / ".env"))
    return k


def get(url, key, timeout=60):
    """One authenticated GET -> parsed JSON (get_raw's bytes, parsed)."""
    return json.loads(get_raw(url, key, timeout))


def get_raw(url, key, timeout=60):
    """One authenticated GET -> the reply's bytes exactly as sent. Asked COMPRESSED on the wire (2026-10-08: a month of 1-minute candles
    came in 1.2 s instead of 3.2 s, a quarter of the bytes) and unpacked here - the bytes returned are the reply's own. A TRANSPORT
    failure (DNS lookup, connection reset, timeout — not an HTTP status) is retried once after a short pause: tens of thousands of fresh
    connections in a facts pass see the occasional resolver hiccup, and one blip must not abort a pass or strand a record."""
    if fileio.WIRE is not None:                     # the wait is named in the asking ask's line, and its pane says so (derivations.on_the_wire)
        with fileio.WIRE("the feed", "waiting for the market's reply"):
            return _get_raw(url, key, timeout)
    return _get_raw(url, key, timeout)


_IDLE = {}                                         # (scheme, host) -> the connections kept open to it, none in use
_IDLE_LOCK = threading.Lock()


def _take(origin, timeout):
    """A connection to the origin: a kept one (True), else a new one (False). Its timeout is this ask's. Every idle one the vendor closed
    is let go first, so none is held past the next ask."""
    with _IDLE_LOCK:
        idle = _IDLE.get(origin) or []
        gone = _closed(idle)
        live = [c for c in idle if not any(c is g for g in gone)]
        conn = live.pop() if live else None
        _IDLE[origin] = live
    for g in gone:
        g.close()
    if conn is not None:
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn, True
    scheme, host = origin
    return (http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection)(host, timeout=timeout), False


def _closed(idle):
    """The idle kept connections the vendor closed: each has something to read while nothing was asked on it (its end, or what no ask
    asked), or cannot be asked about at all (its socket gone under it) - none is asked again."""
    gone = []
    for c in idle:
        try:
            if c.sock is None or select.select([c.sock], [], [], 0)[0]:
                gone.append(c)
        except (OSError, ValueError):                 # a connection that cannot be asked about is gone
            gone.append(c)
    return gone


def _put_back(origin, conn):
    with _IDLE_LOCK:
        _IDLE.setdefault(origin, []).append(conn)


class _Gone(Exception):
    """THE CONNECTION IS GONE: its send failed (`at` 'send'), or its reply ended before its first byte ('reply'); the cause is the failure
    itself. On a kept connection the attempt goes on with what is left of its time (_get_raw); a timeout is never this, nor a reply broken
    mid-way."""

    def __init__(self, at):
        super().__init__(at)
        self.at = at


def _ask(conn, target, key, deadline):
    """One ask on a connection -> (status, reason, headers, the reply's bytes unpacked, whether the connection stays open), its first byte
    awaited until `deadline` (time.monotonic). The reply is read whole, so the connection can carry the next ask. A connection found gone
    raises _Gone; any other failure is raised as itself - the deadline passed as a TimeoutError."""
    try:
        conn.request("GET", target, headers={"Authorization": "Bearer " + key, "Accept-Encoding": "gzip"})
    except TimeoutError:
        raise
    except OSError as e:                              # the send failed
        raise _Gone("send") from e
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("the attempt's time ran out at its send")
    conn.sock.settimeout(left)                        # the first byte is awaited only as long as the attempt has left
    try:
        r = conn.getresponse()
    except ConnectionError as e:                      # the reply ended before its first byte (RemoteDisconnected is one); a timeout is no ConnectionError
        raise _Gone("reply") from e
    body = r.read()
    if (r.getheader("Content-Encoding") or "").lower() == "gzip":
        body = gzip.decompress(body)
    return r.status, r.reason, r.headers, body, not r.will_close


def _get_raw(url, key, timeout):
    u = urlsplit(url)
    origin, target = (u.scheme, u.netloc), (u.path or "/") + ("?" + u.query if u.query else "")
    attempt = 0
    while True:
        deadline = time.monotonic() + timeout           # THE ATTEMPT'S ONE BUDGET: from its start to its reply's first byte, or its counted failure
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break                               # its time spent on connections found gone: the last of them is its failure
            conn, kept = _take(origin, left)
            try:
                status, reason, headers, body, stays = _ask(conn, target, key, deadline)
            except _Gone as e:
                conn.close()
                failed = e.__cause__
                if kept:
                    continue                        # a kept connection found gone is set aside: the attempt goes on with what is left of its time
                break
            except (http.client.HTTPException, OSError) as e:
                conn.close()
                failed = e                          # late, or broken mid-reply: the attempt's failure, on a kept connection as on a fresh one
                break
            if stays:
                _put_back(origin, conn)
            else:
                conn.close()
            if status >= 300:
                raise urllib.error.HTTPError(url, status, reason, headers, io.BytesIO(body))   # a status is an answer (404 = unknown symbol, 429/5xx = the caller's problem, a redirect is never followed), not a blip
            return body
        attempt += 1
        if attempt == 2:
            raise failed
        time.sleep(2)                               # a failure counted: a blip (a resolver hiccup, a reset) - asked once more


MARKET = "@market"                                 # the scope of a reply that holds the whole market (grouped daily) - no ticker has an "@"
SIZES = {"1minute": (1, "minute"), "1day": (1, "day")}   # a candle's size as Polygon names it: multiplier and timespan


def candles(size, scope, frm, to, key, timeout=90):
    """THE ONE ASK FOR CANDLES OF ANY SIZE (2026-10-08: a candle's size is only a parameter) -> the REPLY, kept as sent:
    {"size", "scope", "url", "asked": {"from", "to"}, "asked_at", "got_at", "pages": [bytes, ...]}. `scope` is a ticker as Polygon
    names it (BRK.B) or MARKET (the whole market's candles of one session: `frm` == `to`). RAW, as traded (adjusted=false): splits are
    applied when read, by the security's identity. Every page's bytes are kept (candles_archive keeps them; results() reads them)."""
    mult, span = SIZES[size]
    if scope == MARKET:
        if size != "1day" or frm != to:
            raise ValueError("the whole market is asked one session of 1-day candles at a time, not %s %s..%s" % (size, frm, to))
        url = f"https://api.polygon.io/v2/aggs/grouped/locale/us/market/stocks/{frm}?adjusted=false"
    else:
        url = f"https://api.polygon.io/v2/aggs/ticker/{scope}/range/{mult}/{span}/{frm}/{to}?adjusted=false&sort=asc&limit=50000"
    asked_at = time.time()
    pages, nxt = [], url
    while nxt:
        body = get_raw(nxt, key, timeout)
        pages.append(body)
        nxt = json.loads(body).get("next_url")
    return {"size": size, "scope": scope, "url": url, "asked": {"from": frm, "to": to}, "asked_at": asked_at, "got_at": time.time(), "pages": pages}


def results(reply):
    """A reply's candles: every page's "results", in order (Polygon's dicts as sent)."""
    out = []
    for body in reply["pages"]:
        out += json.loads(body).get("results") or []
    return out


def _selftest():
    import http.server
    import socket
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    conns, socks, mode, seen = [], [], {"hang": 0.0, "vanish": 0, "break": 0, "slow": 0.0, "late_drop": 0.0}, []

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            conns.append(self.client_address)
            socks.append(self.connection)

        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.path)
            if mode["hang"]:
                time.sleep(mode["hang"])               # it accepted the ask and does not answer in time
                return
            if mode["late_drop"]:
                time.sleep(mode["late_drop"])          # it takes the ask, holds it, then drops with no byte
                self.close_connection = True
                return
            if mode["vanish"]:
                mode["vanish"] -= 1
                self.close_connection = True           # it closes before the reply's first byte
                return
            if mode["break"]:
                mode["break"] -= 1
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                self.wfile.write(b'{"partial":')        # ten bytes of a hundred, then the connection breaks
                self.close_connection = True
                return
            if mode["slow"]:
                time.sleep(mode["slow"])
            if self.headers.get("Authorization") != "Bearer rig-key":
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path.startswith("/missing"):
                body = b'{"status": "NOT_FOUND"}'
                self.send_response(404)
            elif self.path.startswith("/packed"):
                body = gzip.compress(b'{"results": [1, 2, 3]}')
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
            elif self.path.startswith("/close"):
                body = b'{"closing": true}'
                self.send_response(200)
                self.send_header("Connection", "close")
            else:
                body = json.dumps({"path": self.path}).encode()
                self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if self.path.startswith("/drop"):
                self.close_connection = True       # the vendor drops a kept connection after this reply, saying nothing: the next ask on it fails
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        got = [json.loads(get_raw(base + "/a?i=%d" % i, "rig-key"))["path"] for i in range(10)]
        chk("ten asks in a row go out on one kept connection, each its own reply", len(conns) == 1 and got == ["/a?i=%d" % i for i in range(10)], (len(conns), got[:3]))
        n0 = len(conns)
        packed = get_raw(base + "/packed", "rig-key")
        chk("a reply packed on the wire is unpacked: the bytes are the reply's own, on the same connection", packed == b'{"results": [1, 2, 3]}' and len(conns) == n0, (packed, len(conns)))
        code = None
        try:
            get_raw(base + "/missing", "rig-key")
        except urllib.error.HTTPError as e:
            code, said_ = e.code, e.read()
        again = json.loads(get_raw(base + "/b", "rig-key"))["path"]
        chk("a status is an answer: HTTPError with its code and its body, and the connection carries the next ask", code == 404 and said_ == b'{"status": "NOT_FOUND"}' and again == "/b" and len(conns) == n0, (code, len(conns)))
        get_raw(base + "/drop", "rig-key")
        t0 = time.perf_counter()
        after = json.loads(get_raw(base + "/c", "rig-key"))["path"]
        took = time.perf_counter() - t0
        chk("a kept connection the vendor dropped: the next ask answers on a fresh one at once, no pause", after == "/c" and len(conns) == n0 + 1 and took < 1.0, (len(conns), took))
        get_raw(base + "/close", "rig-key")
        n1 = len(conns)
        get_raw(base + "/d", "rig-key")
        chk("a reply that says the connection closes: it is not kept, the next ask opens its own", len(conns) == n1 + 1)
        n2, out, errs = len(conns), {}, []

        def asker(i):
            try:
                out[i] = [json.loads(get_raw(base + "/t%d/%d" % (i, k), "rig-key"))["path"] for k in range(10)]
            except Exception as ex:                # the failure is the finding
                errs.append(repr(ex))
        ts = [threading.Thread(target=asker, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        chk("eight askers at once: every reply its own, and no more connections than askers - each kept for the asks after",
            not errs and all(out[i] == ["/t%d/%d" % (i, k) for k in range(10)] for i in range(8)) and len(conns) - n2 <= 8, (errs[:2], len(conns) - n2))
        with _IDLE_LOCK:
            idle = len(_IDLE.get(("http", "127.0.0.1:%d" % srv.server_address[1]), []))
        chk("as many stay open as the askers used at once: the one kept before them and those they opened, none set aside, no count set anywhere", idle == 1 + (len(conns) - n2) <= 8, (idle, len(conns) - n2))
        origin_ = ("http", "127.0.0.1:%d" % srv.server_address[1])
        with _IDLE_LOCK:
            newest, n_idle = _IDLE[origin_][-1], len(_IDLE[origin_])   # the one the next ask takes, among several
        keep_port = newest.sock.getsockname()[1]
        for s_ in socks:                              # the vendor closes every idle connection but that one
            try:
                if s_.getpeername()[1] != keep_port:
                    s_.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        time.sleep(0.3)
        n3 = len(conns)
        last = json.loads(get_raw(base + "/e", "rig-key"))["path"]
        with _IDLE_LOCK:
            left = list(_IDLE.get(origin_, []))
        chk("the vendor closes every idle connection but the newest: the next ask goes out on that one, and every closed one is let go unasked - none held past it",
            n_idle >= 2 and last == "/e" and len(conns) == n3 and len(left) == 1 and left[0] is newest, (n_idle, len(conns) - n3, len(left)))
        mode["vanish"] = 1
        n4, t0 = len(conns), time.perf_counter()
        gone_ok = json.loads(get_raw(base + "/f", "rig-key"))["path"]
        took = time.perf_counter() - t0
        chk("a kept connection gone at once - its reply ends before its first byte: the ask goes on uncounted, answered on a fresh one with no pause",
            gone_ok == "/f" and len(conns) == n4 + 1 and took < 1.0 and seen[-2:] == ["/f", "/f"], (len(conns) - n4, took, seen[-2:]))
        mode["slow"] = 0.3                            # three askers at once, each reply a moment late: three connections, all kept after
        ks_ = [threading.Thread(target=lambda i=i: get_raw(base + "/k%d" % i, "rig-key")) for i in range(3)]
        [t_.start() for t_ in ks_]
        [t_.join() for t_ in ks_]
        mode["slow"] = 0.0
        with _IDLE_LOCK:
            k_kept = len(_IDLE.get(origin_, []))
        mode["hang"], n5, t0, late = 2.5, len(seen), time.perf_counter(), None
        try:
            get_raw(base + "/late", "rig-key", timeout=0.5)
        except OSError as e:
            late = e
        took = time.perf_counter() - t0
        mode["hang"] = 0.0
        chk("a late reply on a kept connection is the ask's own failure: with %d kept, the vendor accepting and never answering, the ask raises its timeout after two asks and one pause - as with none kept" % k_kept,
            k_kept >= 2 and isinstance(late, TimeoutError) and seen[n5:] == ["/late", "/late"] and 2.9 <= took < 4.0, (k_kept, repr(late), seen[n5:], took))
        time.sleep(2.5)                               # the hung asks' handlers end
        get_raw(base + "/g", "rig-key")
        mode["break"], n6, t0 = 1, len(seen), time.perf_counter()
        whole = json.loads(get_raw(base + "/h", "rig-key"))["path"]
        took = time.perf_counter() - t0
        chk("a reply broken mid-body on a kept connection counts as on a fresh one: asked once more after the pause, then answered whole",
            whole == "/h" and seen[n6:] == ["/h", "/h"] and 1.9 <= took < 3.5, (seen[n6:], took))
        with _IDLE_LOCK:
            bad = _IDLE[origin_][-1]
        bad.sock.close()                              # its socket gone under it: select cannot be asked about it
        n7 = len(conns)
        under = json.loads(get_raw(base + "/i", "rig-key"))["path"]
        with _IDLE_LOCK:
            held = list(_IDLE.get(origin_, []))
        chk("a kept connection that cannot be asked about is let go: the ask is answered, every later ask too, and it is held no longer",
            under == "/i" and json.loads(get_raw(base + "/j", "rig-key"))["path"] == "/j" and not any(c_ is bad for c_ in held), (len(conns) - n7, len(held)))
        mute = socket.socket()                         # a peer that takes the connection and then neither reads, answers nor closes
        mute.bind(("127.0.0.1", 0))
        mute.listen(1)
        shut = socket.create_connection(mute.getsockname())
        peer, _a = mute.accept()
        shut.shutdown(socket.SHUT_WR)                  # its send side shut: nothing to read on it, so select sees nothing, and its send fails
        with _IDLE_LOCK:
            deaf = _IDLE[origin_][-1]
        deaf.sock = shut
        found, real_ask = [], _ask

        def seen_ask(*args_):
            try:
                return real_ask(*args_)
            except _Gone as e_:
                found.append(e_.at)
                raise
        globals()["_ask"] = seen_ask
        try:
            n8, t0 = len(conns), time.perf_counter()
            sent = json.loads(get_raw(base + "/l", "rig-key"))["path"]
            took = time.perf_counter() - t0
        finally:
            globals()["_ask"] = real_ask
            peer.close()
            mute.close()
        chk("a kept connection whose send fails is found gone at its send: set aside, the ask answered on another with no pause",
            sent == "/l" and found == ["send"] and took < 1.0, (found, took, len(conns) - n8))
        budget = []
        for k_ in (0, 3, 6):
            with _IDLE_LOCK:
                for c_ in _IDLE.pop(origin_, []):
                    c_.close()
            if k_:
                mode["slow"] = 0.3                    # k askers at once, each reply a moment late: k connections, all kept after
                ks_ = [threading.Thread(target=lambda i=i: get_raw(base + "/m%d" % i, "rig-key")) for i in range(k_)]
                [t_.start() for t_ in ks_]
                [t_.join() for t_ in ks_]
                mode["slow"] = 0.0
            with _IDLE_LOCK:
                kept_ = len(_IDLE.get(origin_, []))
            mode["late_drop"], t0, raised = 0.4, time.perf_counter(), None
            try:
                get_raw(base + "/n", "rig-key", timeout=0.5)
            except OSError as e:
                raised = e
            budget.append((kept_, time.perf_counter() - t0, type(raised).__name__))
            mode["late_drop"] = 0.0
            time.sleep(0.6)                           # the held asks end
        chk("EACH COUNTED ATTEMPT HAS ONE TIME BUDGET: the vendor takes the ask, holds it just under the timeout and drops it with no byte - with 0, 3 and 6 kept the ask raises after two attempts and one pause, within 2 x the timeout + the pause",
            [b_[0] for b_ in budget] == [0, 3, 6] and all(r_ != "NoneType" and 2.0 <= s_ <= 3.25 for _k, s_, r_ in budget), budget)
    finally:
        srv.shutdown()
        srv.server_close()
    hung = socket.socket()                            # a server that takes every connection and hangs up before a reply: a transport failure each time
    hung.bind(("127.0.0.1", 0))
    hung.listen(8)
    taken = []

    def hang_up():
        while True:
            try:
                c, _a = hung.accept()
            except OSError:
                return
            taken.append(1)
            c.recv(65536)
            c.close()
    threading.Thread(target=hang_up, daemon=True).start()
    t0 = time.perf_counter()
    raised = None
    try:
        get_raw("http://127.0.0.1:%d/x" % hung.getsockname()[1], "rig-key", timeout=5)
    except OSError as e:                              # HTTPError is an OSError too: told apart below
        raised = e
    took = time.perf_counter() - t0
    hung.close()
    chk("a transport failure on a fresh connection is asked once more after a pause, then raised as itself (an OSError, never a status): two connections, one pause",
        isinstance(raised, OSError) and not isinstance(raised, urllib.error.HTTPError) and len(taken) == 2 and 1.9 <= took < 3.5, (repr(raised), len(taken), took))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
