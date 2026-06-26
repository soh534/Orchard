"""Local server that auto-syncs the market-explorer data on every page load.

Open via launch.bat (or run `python viz/serve.py --open`). Each load/refresh of
http://localhost:8765 runs refresh.py's staleness check FIRST — instant when the
data is current, ~1-2 min only when there's a genuinely new session to pull —
then serves index.html with a fresh data.js. This is what makes opening OR
hitting F5 always show current data; a plain file:// page can't run Python.
"""

import http.server
import sys
import webbrowser
from functools import partial
from pathlib import Path
from threading import Lock, Timer

import refresh   # same directory

HERE = Path(__file__).resolve().parent
PORT = 8765
_refresh_lock = Lock()   # serialize: concurrent page loads must not refetch in parallel


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        # Only the page load triggers a sync — asset requests (data.js, favicon)
        # are served straight. refresh() is cheap when data is already current.
        # The lock means a second tab/refresh during a 1-2 min refetch WAITS for
        # it, then finds the data current (a no-op) instead of refetching again.
        if self.path in ("/", "/index.html"):
            with _refresh_lock:
                try:
                    refresh.main()
                except Exception as e:
                    print("refresh failed, serving existing data:", e)
        super().do_GET()

    def end_headers(self):
        # Never let the browser cache index.html or data.js, so a plain F5 always
        # shows the freshly-synced data instead of a stale cached copy.
        self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def log_message(self, *args):   # quiet
        pass


def main():
    handler = partial(Handler, directory=str(HERE))
    server = http.server.ThreadingHTTPServer(("", PORT), handler)
    url = f"http://localhost:{PORT}/"
    if "--open" in sys.argv:
        Timer(0.6, lambda: webbrowser.open(url)).start()
    print(f"Market Explorer at {url}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()
