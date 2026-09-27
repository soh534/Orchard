"""The Polygon HTTP helper: the API key (from ../.env, never printed) and one authenticated GET.

Every Polygon reader in the repo goes through these two — the market's daily bars via ingest.py (the
day store), the live snapshot / IPO calendar / dividends in viz/serve.py, EPS in viz/fundq.py. The
per-ticker aggs cache this module used to fill (`.local/cache/aggs`) is retired: the day store holds
the whole market per session, and every name's history is a column of it.
"""

import json
import time
import urllib.error
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _key():
    if os.environ.get("POLYGON_API_KEY"):                    # the process's own environment first (the gate's suite runs in a worktree that has no .env - the supervisor hands the key down)
        return os.environ["POLYGON_API_KEY"].strip()
    if not (ROOT / ".env").exists():
        raise RuntimeError("no POLYGON_API_KEY in the environment and no .env at %s" % ROOT)
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("POLYGON_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("POLYGON_API_KEY not in .env")


def _get(url, key, timeout=60):
    """One authenticated GET -> parsed JSON. A TRANSPORT failure (DNS lookup, connection reset, timeout — not an
    HTTP status) is retried once after a short pause: tens of thousands of fresh connections in a facts pass
    see the occasional resolver hiccup, and one blip must not abort a pass or strand a record."""
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError:
            raise                                   # a status code is an answer (404 = unknown symbol, 429/5xx = the caller's problem), not a blip
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
            time.sleep(2)
