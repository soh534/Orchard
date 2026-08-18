"""The Polygon HTTP helper: the API key (from ../.env, never printed) and one authenticated GET.

Every Polygon reader in the repo goes through these two — the market's daily bars via ingest.py (the
day store), the live snapshot / IPO calendar / dividends in viz/serve.py, EPS in viz/fundq.py. The
per-ticker aggs cache this module used to fill (`.local/cache/aggs`) is retired: the day store holds
the whole market per session, and every name's history is a column of it.
"""

import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _key():
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("POLYGON_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("POLYGON_API_KEY not in .env")


def _get(url, key, timeout=60):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())
