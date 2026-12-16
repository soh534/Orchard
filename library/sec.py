"""THE SEC CLIENT (2026-10-03, one of three copies before - earnings.py, edgar_fin.py, edgar_text.py, each with its own user agent and
timeout): one GET to EDGAR with the identifying User-Agent SEC requires, a transport failure (DNS, a reset, a timeout - not an HTTP status)
tried once more after a short pause, as the Polygon client does. The callers keep their own pace under SEC's 10 requests a second.

THE CONTACT IS THE MACHINE'S SETTING (SEC_CONTACT, library/settings.py), never the code's: a filings pass asks for it before its first name
(contact()), so a machine that gives none stops the filings work at once, saying which setting is missing - never as a company with no filings.

  contact() -> the User-Agent this machine identifies itself with, or settings.Missing
  get(url, timeout=60) -> the body's bytes

Run: python sec.py"""
import sys
import time
import urllib.error
import urllib.request
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import settings


def contact():
    return "Orchard Research " + settings.get("SEC_CONTACT")


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": contact()})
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
    import os
    saved = os.environ.get("SEC_CONTACT")
    os.environ["SEC_CONTACT"] = "contact@example.com"
    if get(base + "/x") != b"filing" or seen[-1] != "Orchard Research contact@example.com":
        fails.append("a GET returns the body and carries the identifying user agent the setting names")
    try:
        get(base + "/404")
        fails.append("an HTTP status is raised, not retried")
    except urllib.error.HTTPError:
        if len(seen) != 2:
            fails.append("a 404 asked once, not retried: %d asks" % len(seen))
    del os.environ["SEC_CONTACT"]
    import tempfile
    from pathlib import Path
    real_root = settings.ROOT
    with tempfile.TemporaryDirectory() as d:
        settings.ROOT = Path(d)                             # a checkout whose .env gives no contact
        try:
            get(base + "/x")
            fails.append("no contact given: the GET was made")
        except settings.Missing as e:
            if len(seen) != 2 or "SEC_CONTACT" not in str(e):
                fails.append("no contact given: nothing is asked, and the error names the setting (%d asks: %s)" % (len(seen), e))
        settings.ROOT = real_root
    if saved is not None:
        os.environ["SEC_CONTACT"] = saved
    srv.shutdown()
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
