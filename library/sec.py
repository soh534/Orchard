"""THE SEC CLIENT (2026-10-03, one of three copies before - earnings.py, edgar_fin.py, edgar_text.py, each with its own user agent and
timeout): one GET to EDGAR with the identifying User-Agent SEC requires, a transport failure (DNS, a reset, a timeout - not an HTTP status)
tried once more after a short pause, as the Polygon client does. The callers keep their own pace under SEC's 10 requests a second.

  get(url, timeout=60) -> the body's bytes

Run: python sec.py"""
import sys
import time
import urllib.error
import urllib.request
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

UA = {"User-Agent": "Orchard Research owner2@example.invalid"}


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise                                           # a status is an answer (404 = no such filing), not a blip
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
            time.sleep(2)


def _selftest():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    fails = []
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("User-Agent"))
            if self.path == "/404":
                self.send_response(404); self.end_headers(); return
            body = b"filing"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    if get(base + "/x") != b"filing" or seen[-1] != UA["User-Agent"]:
        fails.append("a GET returns the body and carries the identifying user agent")
    try:
        get(base + "/404")
        fails.append("an HTTP status is raised, not retried")
    except urllib.error.HTTPError:
        if len(seen) != 2:
            fails.append("a 404 asked once, not retried: %d asks" % len(seen))
    srv.shutdown()
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
