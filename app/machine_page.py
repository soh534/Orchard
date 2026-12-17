"""A SESSION OPENS THE APP AS THE MACHINE (WHO MADE A SAVED STRATEGY). Whose ask an ask is, is read by the server from one mark (serve.py
_machine: X-Orchard-Machine); landing, refresh and the server's own children mark theirs. A page a session opens in a headless browser
makes its asks through the page, so this is the one way a session opens it: a browser context whose every ask - the document, its scripts,
every fetch and write - carries the mark. The server then takes them as the machine's: a strategy saved lands in the machine's half of the
saved list, never in the user's; none of them is a line of the user's ask record or of the user's wait.

  with machine_page.opened(port) as page: ...   a headless Chromium page on http://127.0.0.1:<port>/index.html, its context marked
  machine_page.context(browser, **kw)            a context of a browser the session holds, marked (kw: Playwright's own, e.g. viewport)
  python app/machine_page.py --selftest          a page opened here: every ask it makes carries the mark; a bare page's carry none

WHAT THIS CANNOT PREVENT: a page opened any other way - a bare Playwright context, a browser by hand - carries no mark, and the server takes
its asks, and its saves, for the user's. The mark is the asker's word; nothing on the wire tells a session's browser from the user's."""
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

MARK = {"X-Orchard-Machine": "1"}


def context(browser, **kw):
    """A browser context whose every ask carries the machine's mark."""
    return browser.new_context(extra_http_headers=dict(kw.pop("extra_http_headers", None) or {}, **MARK), **kw)


@contextlib.contextmanager
def opened(port, path="/index.html", **kw):
    """A headless page of the app on `port`, opened as the machine, loaded; closed with its browser on leaving."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        try:
            pg = context(b, **kw).new_page()
            pg.goto("http://127.0.0.1:%d%s" % (port, path), wait_until="load", timeout=120000)
            yield pg
        finally:
            b.close()


def _selftest():
    """A hand server recording each ask's headers; a page opened here asks its document, a script, a fetch and a write - each carries the mark;
    the same page opened in a bare context carries none."""
    import http.server
    import threading
    seen = []
    PAGE = (b"<!doctype html><script src='/s.js'></script><script>fetch('/a').then(() => fetch('/saved?do=save&name=x', {method: 'POST', body: '{}'}))"
            b".then(() => { document.title = 'done'; });</script>")

    class H(http.server.BaseHTTPRequestHandler):
        def _one(self):
            seen.append((self.command, self.path.split("?")[0], self.headers.get("X-Orchard-Machine")))
            body = PAGE if self.path.startswith("/index.html") else b"{}" if self.path != "/s.js" else b"window.s = 1;"
            self.send_response(200)
            self.send_header("Content-Type", "text/html" if self.path.startswith("/index.html") else "application/javascript" if self.path == "/s.js" else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._one()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self._one()

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    ok = True
    try:
        with opened(port) as pg:
            pg.wait_for_function("document.title === 'done'", timeout=30000)
        marked = [x for x in seen if x[1] != "/favicon.ico"]
        c1 = [x[1] for x in marked] == ["/index.html", "/s.js", "/a", "/saved"] and all(x[2] == "1" for x in marked)
        print(("PASS " if c1 else "FAIL ") + "A SESSION OPENS THE APP AS THE MACHINE: a page opened here asks its document, its script, a read and a write, and every one carries the machine's mark", "" if c1 else marked)
        ok = ok and c1
        seen.clear()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            try:
                pg = b.new_context().new_page()
                pg.goto("http://127.0.0.1:%d/index.html" % port, wait_until="load")
                pg.wait_for_function("document.title === 'done'", timeout=30000)
            finally:
                b.close()
        bare = [x for x in seen if x[1] != "/favicon.ico"]
        c2 = len(bare) == 4 and all(x[2] is None for x in bare)
        print(("PASS " if c2 else "FAIL ") + "...and the same page opened bare carries none: the server would take its asks for the user's (what this cannot prevent)", "" if c2 else bare)
        ok = ok and c2
    finally:
        srv.shutdown()
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    print(__doc__)
