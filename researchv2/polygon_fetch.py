"""Fetch Polygon daily aggregates for the survivorship-free S&P universe.

One call per ticker (8 years of daily bars fits in a page); delisted names return
their real partial history. Cached per-ticker in _polycache/aggs/ (resumable: a
re-run skips tickers already pulled). Key read from ../.env, never printed.
"""

import json
import urllib.request
import urllib.error
from pathlib import Path

import pandas as pd

from sp500_universe import universe   # same dir

from paths import AGGS as CACHE, GROUPED   # per-machine caches: per-ticker daily aggs; the whole-market grouped day files

ROOT = Path(__file__).resolve().parent.parent
START = "2018-01-01"
import datetime as _dt
END = _dt.date.today().isoformat()


def _key():
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("POLYGON_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("POLYGON_API_KEY not in .env")


def _get(url, key):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def fetch_one(ticker, key):
    poly = ticker.replace("-", ".")              # Polygon uses BRK.B not BRK-B
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/day/{START}/{END}"
           f"?adjusted=true&limit=50000")
    rows = []
    while url:
        d = _get(url, key)
        rows += d.get("results", [])
        url = d.get("next_url")
    return rows


# --- incremental refresh: append genuinely-new sessions, no re-download ---

def latest_expected_session():
    """Most recent weekday whose US close (~4pm ET) has passed (holiday-blind;
    the .last_refresh marker in refresh.py absorbs holidays)."""
    now_et = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=4)).replace(tzinfo=None)
    d = now_et.date()
    if now_et.hour < 16:
        d -= _dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= _dt.timedelta(days=1)
    return d


def cache_last_date():
    """Last trading day in the cache (SPY = the calendar anchor)."""
    f = CACHE / "SPY.json"
    if not f.exists():
        return None
    rows = json.loads(f.read_text())
    return pd.to_datetime(max(r["t"] for r in rows), unit="ms").date() if rows else None


def _grouped(date, key):
    """The whole US market for one session (one grouped-daily call) — and SAVE it to the grouped cache
    (.local/grouped/{date}.json, the same file grouped_backfill.py writes for history). This is the
    complete-universe source dataset.bin is built from; the old pipeline made this exact call and threw
    the response away after picking out the S&P names, so the whole-market side of the dataset could only
    advance by a manual backfill run. Atomic write: never a half-written day file for the builder."""
    url = f"https://api.polygon.io/v2/aggs/grouped/locale/us/market/stocks/{date}?adjusted=true"
    res = _get(url, key).get("results", []) or []
    if res:
        tmp = GROUPED / f"{date}.json.tmp"
        tmp.write_text(json.dumps(res))
        tmp.replace(GROUPED / f"{date}.json")
    return res


def _append_bar(ticker, bar, key=None):
    f = CACHE / f"{ticker}.json"
    rows = json.loads(f.read_text()) if f.exists() else []
    # Dedup by SESSION DATE, not raw ms: the aggs endpoint stamps a day at midnight ET
    # (04:00/05:00 UTC), the grouped-daily endpoint at 4pm ET (20:00 UTC) — ms-equality
    # called those different bars and doubled 2026-06-26 across the cache (the MRNA/KO
    # duplicate-candle incident).
    day = lambda ms: pd.to_datetime(ms, unit="ms").strftime("%Y-%m-%d")
    bd = day(bar["t"])
    if any(day(r["t"]) == bd for r in rows[-6:]):      # dedup the recent tail
        return
    prev, cur = (rows[-1].get("c") if rows else None), bar.get("c")
    if key and prev and cur and prev > 0 and cur > 0 and max(prev / cur, cur / prev) >= 1.9:
        # A >=1.9x overnight jump = a stock split the grouped-daily append can't back-adjust
        # (the new day is post-split but the cached HISTORY isn't re-adjusted). Re-fetch the full
        # ADJUSTED series — authoritative: a real split comes back correctly back-adjusted, a real
        # crash (a dying stock's -50% day) comes back unchanged. No heuristic split-vs-crash guess.
        try:
            full = fetch_one(ticker, key)
            if full:
                f.write_text(json.dumps(full))
                print(f"  {ticker}: {max(prev/cur, cur/prev):.1f}x jump {prev:.1f}->{cur:.1f} — re-fetched full adjusted history")
                return
        except Exception as e:
            print(f"  {ticker}: jump re-fetch failed ({str(e)[:60]}) — appended raw")
    rows.append({k: bar[k] for k in ("v", "vw", "o", "c", "h", "l", "t", "n") if k in bar})
    f.write_text(json.dumps(rows))


def _watchlist():
    """Watchlist extras (researchv2/watchlist.txt) — charted on demand, but the bulk
    refresh must keep them current too, or they silently lag the S&P universe."""
    wf = Path(__file__).resolve().parent / "watchlist.txt"
    if not wf.exists():
        return []
    return [s for s in (l.strip().upper() for l in wf.read_text(encoding="utf-8").splitlines())
            if s and not s.startswith("#")]


def update_to(target):
    """Append missing sessions (cache_last+1 .. target) FROM POLYGON: SPY fixes the
    real trading days, grouped-daily fills the universe AND the watchlist for each.
    Returns new last date."""
    key = _key()
    last = cache_last_date()
    if last is None or last >= target:
        return last
    fr = (last + _dt.timedelta(days=1)).isoformat()
    spy_new = fetch_one_range("SPY", fr, target.isoformat(), key)
    for bar in spy_new:
        _append_bar("SPY", bar, key)
    watch = _watchlist()
    p2o = {t.replace("-", "."): t for t in universe()}
    for t in watch:                                    # watchlist extras ride the same grouped fill as the S&P universe
        p2o.setdefault(t.replace("-", "."), t)
    for bar in spy_new:                                # one grouped call per real trading day
        d = pd.to_datetime(bar["t"], unit="ms").date()
        for b in _grouped(d.isoformat(), key):
            if b.get("T") in p2o:
                _append_bar(p2o[b["T"]], b, key)
    for t in watch:                                    # OTC/foreign extras aren't in the us-stocks grouped set -> top up individually
        f = CACHE / f"{t}.json"
        cur = None
        if f.exists():
            rows = json.loads(f.read_text())
            if rows:
                cur = pd.to_datetime(max(r["t"] for r in rows), unit="ms").date()
        if cur is None or cur < target:
            try:
                full = fetch_one(t, key)
                if full:
                    f.write_text(json.dumps(full))
            except Exception as e:
                print(f"  {t}: extra top-up failed ({str(e)[:50]})")
    return cache_last_date()


def resettle_recent(n_sessions=7, key=None):
    """Re-pull the last n sessions from grouped-daily and OVERWRITE the cache.

    Off-exchange (dark-pool / block / internalized) trades report to the tape with a delay --
    a chunk lands AFTER the 4pm close. So a daily bar first captured the evening of its session
    is a preliminary UNDERCOUNT (~lit-only volume); Polygon revises it upward as late prints
    settle (within ~1-2 days). The append-only pipeline froze those preliminary values forever
    (_append_bar's date-dedup blocks any re-write), which made stored recent volumes ~30% low.
    This re-fetches the settled bars and overwrites them. Returns the count of bars changed."""
    key = key or _key()
    spy_f = CACHE / "SPY.json"
    if not spy_f.exists():
        return 0
    spy = json.loads(spy_f.read_text())
    day = lambda ms: pd.to_datetime(ms, unit="ms").strftime("%Y-%m-%d")   # session date, same rule as _append_bar
    recent = sorted({day(r["t"]) for r in spy})[-n_sessions:]
    p2o = {t.replace("-", "."): t for t in universe()}   # Polygon symbol -> cache symbol (BRK.B -> BRK-B)
    for t in _watchlist():
        p2o.setdefault(t.replace("-", "."), t)
    settled = {}
    for d in recent:
        for b in _grouped(d, key):                       # one grouped call gets the whole market for a day
            if b.get("T") in p2o:
                settled[(p2o[b["T"]], d)] = b
    changed = 0
    for sym in {s for (s, _d) in settled}:
        f = CACHE / f"{sym}.json"
        if not f.exists():
            continue
        rows = json.loads(f.read_text())
        idx = {day(r["t"]): i for i, r in enumerate(rows)}
        dirty = False
        for d in recent:
            b = settled.get((sym, d))
            if b is None or d not in idx:                # only re-settle days already in the cache -- appending new days is update_to's job
                continue
            if rows[idx[d]].get("v") != b.get("v"):      # volume grew as late off-exchange settled -> overwrite the frozen bar
                rows[idx[d]] = b
                dirty = True
                changed += 1
        if dirty:
            f.write_text(json.dumps(rows))
    return changed


def fetch_one_range(poly_ticker, fr, to, key):
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly_ticker}/range/1/day/{fr}/{to}"
           f"?adjusted=true&limit=50000")
    rows = []
    while url:
        d = _get(url, key)
        rows += d.get("results", [])
        url = d.get("next_url")
    return rows


def main():
    key = _key()
    u = universe()
    got = empty = err = 0
    for i, t in enumerate(u):
        f = CACHE / f"{t}.json"
        if f.exists():
            got += 1
            continue
        try:
            rows = fetch_one(t, key)
            f.write_text(json.dumps(rows))
            if rows:
                got += 1
            else:
                empty += 1
                print(f"  {t}: NO DATA")
        except Exception as e:
            err += 1
            print(f"  {t}: ERR {str(e)[:80]}")
        if i % 50 == 0:
            print(f"{i}/{len(u)} ...", flush=True)
    print(f"DONE: {got} with data, {empty} empty, {err} errors, of {len(u)} tickers")


if __name__ == "__main__":
    main()
