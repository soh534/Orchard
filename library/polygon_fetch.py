"""The Polygon HTTP helper: the API key (from ../.env, never printed) and one authenticated GET.

Every Polygon reader in the repo goes through these two — the market's daily bars via ingest.py (the
day store), the live snapshot / IPO calendar / dividends in viz/serve.py, EPS in viz/fundq.py. The
per-ticker aggs cache this module used to fill (`.local/cache/aggs`) is retired: the day store holds
the whole market per session, and every name's history is a column of it.
"""

import fileio
import gzip
import json
import time
import urllib.error
import os
import urllib.request
from pathlib import Path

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


def _get_raw(url, key, timeout):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Accept-Encoding": "gzip"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                return gzip.decompress(body) if (r.headers.get("Content-Encoding") or "").lower() == "gzip" else body
        except urllib.error.HTTPError:
            raise                                   # a status code is an answer (404 = unknown symbol, 429/5xx = the caller's problem), not a blip
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
            time.sleep(2)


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
