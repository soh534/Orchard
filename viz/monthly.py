"""~30y of COMPLETED monthly closes per ticker — the raw-fact reader behind the ultra-long-EMA List
screens (the 200-month EMA; Polygon's plan caps at 10y so it cannot serve one).

Yahoo chart api, split-adjusted quote.close — the same adjustment convention as Polygon; NOT adjclose,
whose dividend adjustment would deflate a 16-year MA on any yielder. Disk-cached per ticker under
paths.MONTHLY ({TK}.json = {"m": [{"d": "YYYY-MM", "c": close}, ...]}, atomic write); refetched after
~3 days; the CURRENT partial month is dropped — the screen substitutes the cursor date's own price.
ONE reader: derivations.lemarows (the served screen) and the /monthly facts endpoint (the parity
oracle's feed) both read through here, so they cannot drift.
"""

import datetime as dt
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_RESEARCH = Path(__file__).resolve().parent.parent / "researchv2"   # `paths` lives there
if str(_RESEARCH) not in sys.path:
    sys.path.insert(0, str(_RESEARCH))
from paths import MONTHLY

STALE = 3 * 86400          # s: a completed-months series barely changes; refetch every ~3 days
WORKERS = 6                # parallel Yahoo fetches on a cold pool (the browser used to fire ~6 in parallel)
FAIL_TTL = 3600            # s: a failed fetch (a delisted name Yahoo no longer serves, a hiccup) is remembered in-process this long — the pool does not re-issue the doomed call on every key
_failed = {}               # ticker -> time.time() of the last failed fetch (process lifetime, TTL-bounded)


def _fetch(tk):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{tk}?interval=1mo&range=30y"
    d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
    res = (d.get("chart", {}).get("result") or [{}])[0]
    ts = res.get("timestamp") or []
    cl = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    cm = dt.date.today().strftime("%Y-%m")
    rows = []
    for i in range(min(len(ts), len(cl))):
        if cl[i] is None:
            continue
        ds = dt.datetime.fromtimestamp(ts[i], dt.timezone.utc).strftime("%Y-%m")
        if ds >= cm:
            continue                                     # drop the CURRENT partial month
        rows.append({"d": ds, "c": cl[i]})
    return rows


def closes(tk):
    """Completed monthly closes for one ticker: [{d: 'YYYY-MM', c}] ascending. Raises on a fetch failure."""
    tk = tk.upper().replace(".", "-").strip()
    if not tk:
        raise RuntimeError("no ticker")
    f = MONTHLY / f"{tk}.json"
    if not f.exists() or time.time() - f.stat().st_mtime > STALE:
        if time.time() - _failed.get(tk, 0) < FAIL_TTL:
            raise RuntimeError(f"{tk}: monthly fetch failed within the last {FAIL_TTL // 60} min")
        try:
            rows = _fetch(tk)
        except Exception:
            _failed[tk] = time.time()
            raise
        _failed.pop(tk, None)
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"m": rows}))
        tmp.replace(f)                                   # atomic: never a half-written series
    return json.loads(f.read_text())["m"]


def closes_many(tickers, progress=None):
    """{ticker: rows | None} for a pool (None = that name's fetch failed). Parallel over the cold names;
    `progress(done, total)` reports names landed so a cold pool fills a real bar."""
    out = {}
    tks = list(dict.fromkeys(tickers))
    N = len(tks)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(closes, tk): tk for tk in tks}
        done = 0
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                out[tk] = fut.result()
            except Exception:
                out[tk] = None
            done += 1
            if progress is not None:
                progress(done, N)
    return out
