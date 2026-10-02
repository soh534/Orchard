"""Polygon 1-minute aggregates for a single ticker over a date range.

Powers the industry-standard volume profile (distribute each minute's volume across
its [low, high] into price bins) and, later, intraday candles. Fetched on demand and
cached per ticker-month on the shared cache: past months are immutable, the
current month is refreshed when the cache predates today. Key from ../.env, never printed.

  python polygon_minute.py NVDA 2026-01-01 2026-06-30   # ad-hoc pull/inspect
"""

import datetime as dt
import json
import time
import os
import urllib.request
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
from pathlib import Path

import minute_store as _mstore       # minutes.bin: the binary minute store (same encoding as dataset.bin)
from paths import MINUTE as CACHE    # per-machine minute cache dir (holds minutes.bin + manifest)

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


def _get(url, key):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})   # key stays out of the URL
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


def _month_bounds(y, m):
    a = dt.date(y, m, 1)
    b = (dt.date(y + 1, 1, 1) if m == 12 else dt.date(y, m + 1, 1)) - dt.timedelta(days=1)
    return a.isoformat(), b.isoformat()


def _fetch_month(ticker, y, m, key):
    poly = ticker.replace("-", ".")                  # Polygon uses BRK.B not BRK-B
    a, b = _month_bounds(y, m)
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/minute/{a}/{b}"
           f"?adjusted=true&sort=asc&limit=50000")
    rows = []
    while url:
        d = _get(url, key)
        rows += d.get("results", [])
        url = d.get("next_url")
    return rows


def month_bars(ticker, y, m, key=None):
    """Cached minute bars for (ticker, year, month), complete-by-WRITE-TIME rather than by
    calendar position: a file is trusted only if it was written AFTER the last close it is
    supposed to contain. ET-anchored, because a local-date rule breaks from Japan (a cache
    written mid-US-session is already the NEXT local day, so it looks fresh while missing the
    rest of the session and all of after-hours).

    2026-08-01: the old rule tested the MONTH ("is it the current one?"), not the FILE. A July
    cache written on the 26th covered only the 1st-24th; at midnight on Aug 1 July became a
    "past month" and froze PERMANENTLY incomplete — every intraday chart of Jul 27-31 drew
    nothing, silently, and would have done the same for the tail of every month thereafter.
    "Exists" != "complete" — the same rule the announcement bus applies to the per-ticker
    stores and the freshness chip applies to itself.

    Storage is the binary minutes.bin (minute_store), same encoding as dataset.bin — the per-ticker-
    month JSON cache is retired. Only the STORAGE changed; the complete-by-write-time freshness RULE
    is byte-for-byte the same (a segment is trusted only if it was WRITTEN after the last close it
    must contain), reading the segment's stored write-epoch instead of a file's st_mtime."""
    et_now = _et_now()
    off = _et_offset(dt.datetime.now(dt.timezone.utc).date())
    current = (y == et_now.year and m == et_now.month)
    seg_mt = _mstore.segment_mtime(ticker, y, m)
    if seg_mt is not None:
        # "Closed" for freshness = 20:30 ET, not 20:00: the feed trails ~15 min, so a segment written
        # 20:05 was trusted forever while permanently missing the 19:45-20:00 tail. The write must
        # postdate the close PLUS the delay for the tail to have been available to it.
        if current:                                  # the latest 20:30 (close + feed delay) that has already happened
            need_through = et_now.replace(hour=20, minute=30, second=0, microsecond=0)
            if et_now < need_through:
                need_through -= dt.timedelta(days=1)
        else:                                        # a PAST month is complete only once its OWN final day closed (+ delay)
            nxt = dt.datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
            need_through = (nxt - dt.timedelta(days=1)).replace(hour=20, minute=30, second=0, microsecond=0)
        mtime_et = (dt.datetime.fromtimestamp(seg_mt, dt.timezone.utc) + dt.timedelta(hours=off)).replace(tzinfo=None)
        if mtime_et >= need_through:                 # written after everything it should hold (intra-session growth comes from /live)
            return _mstore.read_month(ticker, y, m)
    return _fetch_shared(ticker, y, m, key or _key())


_INFLIGHT, _INFLIGHT_GUARD = {}, threading.Lock()   # (ticker, y, m) -> the Future of the one fetch in flight: whoever needs that month waits on IT, never on another request's other months (2026-09-26)


def _fetch_shared(ticker, y, m, key):
    """One download per month however many requests want it at once: the first caller fetches and writes, the others wait for that
    same future. A cancelled request simply stops asking for months; a month already in flight completes into the store for the next."""
    k = (ticker, y, m)
    with _INFLIGHT_GUARD:
        fut = _INFLIGHT.get(k)
        mine = fut is None
        if mine:
            fut = _INFLIGHT[k] = Future()
    if not mine:
        return fut.result()
    try:
        rows = _fetch_month(ticker, y, m, key)
        _mstore.write_month(ticker, y, m, rows, time.time())                 # the store is safe across processes (its file lock): every instance keeps what it fetched
        fut.set_result(rows)
        return rows
    except BaseException as ex:
        fut.set_exception(ex)
        raise
    finally:
        with _INFLIGHT_GUARD:
            _INFLIGHT.pop(k, None)


def _selftest():
    """The in-flight sharing, rigged: eight threads want the same month at once -> one download; a second month is its own."""
    import time as _t
    calls = []
    store = {}
    orig = (globals()["_fetch_month"], _mstore.write_month, _mstore.read_month, _mstore.segment_mtime)
    def fake_fetch(ticker, y, m, key):
        calls.append((ticker, y, m)); _t.sleep(0.2); return [{"t": y * 100 + m}]
    globals()["_fetch_month"] = fake_fetch
    _mstore.write_month = lambda ticker, y, m, rows, mtime: store.__setitem__((ticker, y, m), rows)
    _mstore.read_month = lambda ticker, y, m: store[(ticker, y, m)]
    _mstore.segment_mtime = lambda ticker, y, m: None
    try:
        out = {}
        def want(i, m):
            out[i] = month_bars("RIG", 2025, m, key="k")
        ths = [threading.Thread(target=want, args=(i, 1 if i < 8 else 2)) for i in range(9)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        ok1 = calls.count(("RIG", 2025, 1)) == 1 and calls.count(("RIG", 2025, 2)) == 1 and all(out[i] == [{"t": 202501}] for i in range(8)) and out[8] == [{"t": 202502}]
        print(("PASS " if ok1 else "FAIL ") + "eight requests for one month = one download, all served; another month is its own download", calls)
        ok2 = not _INFLIGHT
        print(("PASS " if ok2 else "FAIL ") + "the registry is empty afterwards")
        print("RESULT:", "ALL PASS" if ok1 and ok2 else "FAILURES")
        return ok1 and ok2
    finally:
        globals()["_fetch_month"], _mstore.write_month, _mstore.read_month, _mstore.segment_mtime = orig


def _et_offset(d):
    """US Eastern UTC offset in hours for date d (DST-aware, no tzdata dependency):
    EDT (-4) from the 2nd Sunday of March to the 1st Sunday of November, else EST (-5)."""
    mar = dt.date(d.year, 3, 1); start = mar + dt.timedelta(days=(6 - mar.weekday()) % 7 + 7)
    nov = dt.date(d.year, 11, 1); end = nov + dt.timedelta(days=(6 - nov.weekday()) % 7)
    return -4 if start <= d < end else -5


def _et(t_ms):
    u = dt.datetime.fromtimestamp(t_ms / 1000, dt.timezone.utc)
    return u + dt.timedelta(hours=_et_offset(u.date()))


_TODAY_CACHE = {}   # ticker -> (fetch_epoch, today_iso, rows): today's not-yet-settled minutes, briefly cached
_TODAY_TTL = 30.0   # s — clients re-ask ~60s; a 30s server cache stays fresh yet caps API hits under concurrent /candles


def _et_now():
    now_utc = dt.datetime.now(dt.timezone.utc)
    return (now_utc + dt.timedelta(hours=_et_offset(now_utc.date()))).replace(tzinfo=None)


def _fetch_today(ticker, key):
    """Today's (ET) 1-minute bars from Polygon (15-min delayed). Deliberately NOT written to
    minutes.bin — the immutable store holds only settled sessions; today's rows are re-fetched
    (briefly cached) until the month segment's write-time rule settles them."""
    today = _et_now().date().isoformat()
    poly = ticker.replace("-", ".")
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/minute/{today}/{today}"
           f"?adjusted=true&sort=asc&limit=50000")
    rows = []
    while url:
        d = _get(url, key)
        rows += d.get("results", [])
        url = d.get("next_url")
    return rows


def today_rows(ticker, key=None):
    """Today's minutes — the tail of the minute source that minutes.bin can't hold yet. NOT a mode:
    bars_range overlays these whenever the asked window reaches today, so every consumer (intraday
    candles, session flow, later the server-side intraday indicators) simply sees all the bars that
    exist. The only clock-awareness is fetch economy: outside the hours when new bars can arrive
    (ET weekday 04:00 pre-market -> 20:30 = extended close + the feed's 15-min delay), nothing new
    exists to ask for — return [] without an API call (the settled store covers everything else)."""
    et = _et_now()
    mins = et.hour * 60 + et.minute
    if et.weekday() >= 5 or mins < 240 or mins >= 1230:
        return []
    today = et.date().isoformat()
    ent = _TODAY_CACHE.get(ticker)
    now = time.time()
    if ent and ent[1] == today and (now - ent[0]) < _TODAY_TTL:
        return ent[2]
    try:
        rows = _fetch_today(ticker, key or _key())
    except Exception:
        rows = ent[2] if (ent and ent[1] == today) else []   # transient feed error: keep the last good rows, never fail the candle
    _TODAY_CACHE[ticker] = (now, today, rows)
    return rows


def bars_range(ticker, start, end, key=None, rth=True, progress=None):
    """Minute bars (Polygon agg dicts: t, o, h, l, c, v, ...) for [start, end] inclusive,
    assembled from the per-month cache (fetching only months not yet cached). rth=True keeps
    only the regular session - the exchange calendar's open to its close, early closes included
    (library/timeline.py) - the standard basis for a volume profile and a candle's VWAP.
    `progress(done, total)` (optional) fires as each month lands so a cold multi-month fetch (the
    off-exchange-volume wait) can fill a REAL bar (months-completed / total), not a fake sweep.
    A window reaching today also gets today's not-yet-settled minutes (today_rows) — no flag, no
    mode: cached rows at/after the first today-row are dropped and today's appended (the one merge
    rule, formerly the browser's _mergeLive — at the minute source so every consumer inherits it)."""
    key = key or _key()
    s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    months, y, m = [], s.year, s.month
    while (y, m) <= (e.year, e.month):
        months.append((y, m)); m, y = (1, y + 1) if m == 12 else (m + 1, y)
    N = len(months)
    parts_by_ym = {}
    if progress is not None:
        progress(0, N)
    ex = ThreadPoolExecutor(max_workers=min(8, N))                   # months are I/O-bound; fetch concurrently (each caches its own file)
    try:
        futs = {ex.submit(month_bars, ticker, ym[0], ym[1], key): ym for ym in list(reversed(months))}   # newest first: a shorter window's months land first
        done = 0
        for fut in as_completed(futs):
            parts_by_ym[futs[fut]] = fut.result()
            done += 1
            if progress is not None:
                progress(done, N)                                   # report completions as they arrive (out of order under the pool); a cancelled job raises here
    except BaseException:
        ex.shutdown(wait=False, cancel_futures=True)                # THE 5-YEAR STALL (2026-09-26): the pool's context manager waited for every submitted month even after the cancel; pending months are dropped, the few in flight finish into their own cache files
        raise
    ex.shutdown(wait=True)
    parts = [parts_by_ym[ym] for ym in months]                      # reassemble in chronological order
    out = [r for part in parts for r in part]
    if e >= _et_now().date():                                       # window reaches today -> the not-yet-settled tail is part of "all the bars there are"
        tr = today_rows(ticker, key)
        if tr:
            t0 = tr[0]["t"]
            n = len(out)
            while n > 0 and out[n - 1]["t"] >= t0:                  # cut any cached overlap of today's coverage (idempotent: today_rows covers from today's first bar)
                n -= 1
            out = out[:n] + tr                                      # today's rows pass through the same session filter below as cached ones
    res = []
    cal = None
    if rth:
        import exchange_time as XT
        cal = XT.Calendar.xnys()
    for r in out:
        et = _et(r.get("t", 0))
        if not (s <= et.date() <= e):
            continue
        if rth and cal.session_at(int(r.get("t", 0) // 60000)) is None:   # outside the exchange's session (an early close ends it at 13:00)
            continue
        res.append(r)
    return res


_FLOW_CACHE = {}   # (ticker, start, end, rth) -> per-session sums; computed from the immutable minute cache


def session_flow(ticker, start, end, key=None, rth=True, progress=None):
    """Per-SESSION 1-minute money-flow sums for CMF (fine). For each RTH date in [start, end]:
    mfv = Σ(MFM_min · vol_min), vol = Σ vol_min, where MFM = ((c-l)-(h-c))/(h-l). Collapses the
    minutes to two floats per session so the browser gets EXACT 1-minute-attributed CMF on a
    daily/weekly/monthly chart without shipping the raw minutes (a Max view is ~4KB, not ~120MB).
    The window rolls over these on the client, so daily/weekly/monthly all share one minute basis.
    `progress` is forwarded to bars_range so the off-exchange fetch fills a real months-done bar."""
    ck = (ticker, start, end, rth)
    if ck in _FLOW_CACHE:
        return _FLOW_CACHE[ck]
    bars = bars_range(ticker, start, end, key, rth=rth, progress=progress)
    by = {}
    for r in bars:
        h, l, c, v = r.get("h"), r.get("l"), r.get("c"), r.get("v")
        if h is None or l is None or c is None or v is None or v <= 0 or h <= l:
            continue
        d = _et(r["t"]).date().isoformat()
        s = by.get(d)
        if s is None:
            s = by[d] = [0.0, 0.0]
        s[0] += ((c - l) - (h - c)) / (h - l) * v
        s[1] += v
    rows = [{"d": d, "mfv": by[d][0], "vol": by[d][1]} for d in sorted(by)]
    _FLOW_CACHE[ck] = rows
    return rows


def bucket_ohlc(bars, key_fn):
    """THE OHLC bucketer: fold chronological raw bars (agg dicts with o/h/l/c/v/vw) into candles keyed by
    key_fn(bar) -> sortable key. Each candle = first open, max high, min low, last close, Σvol, and the
    volume-weighted vw (Σ(vw·vol)/Σvol over its bars with a VWAP and volume; None when it has none -
    a VWAP is its trades' or nothing, never the close standing in). An intraday candle's VWAP is this sum
    over its minutes; a day's is the day store's (Polygon's day figure), a week's or a month's this sum over
    its days (one VWAP per candle, the one the chart draws and the swings read). Output is ordered by
    FIRST APPEARANCE — which is chronological, because the input bars are chronological and a bucket's
    bars are contiguous. (NOT key-sorted: intraday keys like "2026-07-15#78" would misorder under string
    sort — "#100" < "#78" — and PRE/POST pool keys don't sort either. First-appearance is correct for
    every resolution.) This is the ONE candle reducer for EVERY resolution — minute→N-minute intraday
    AND daily→weekly/monthly — the OHLC analogue of session_flow's per-session sum, so candle
    aggregation lives in exactly one place instead of the browser's four render forks. Bars MUST arrive
    in chronological order (bars_range and the dataset columns already are). A bar with any null O/H/L/C
    is skipped (a survivorship gap / missing session); a bucket whose every bar is null yields no candle."""
    acc, order = {}, []
    for b in bars:
        o, h, l, c = b.get("o"), b.get("h"), b.get("l"), b.get("c")
        if o is None or h is None or l is None or c is None:
            continue
        k = key_fn(b)
        a = acc.get(k)
        if a is None:
            a = acc[k] = {"o": o, "h": h, "l": l, "c": c, "vol": 0.0, "vwv": 0.0, "vv": 0.0}
            order.append(k)
        else:
            if h > a["h"]:
                a["h"] = h
            if l < a["l"]:
                a["l"] = l
            a["c"] = c
        v = b.get("v") or 0.0
        a["vol"] += v
        vw = b.get("vw")
        if vw is not None and v > 0:
            a["vwv"] += vw * v
            a["vv"] += v
    out = []
    for k in order:                                       # first-appearance order = chronological (see docstring)
        a = acc[k]
        out.append({"key": k, "o": a["o"], "h": a["h"], "l": a["l"], "c": a["c"],
                    "v": a["vol"], "vw": (a["vwv"] / a["vv"] if a["vv"] > 0 else None)})
    return out


_DAILY_CACHE = {}   # (ticker, start, end) -> {date: consolidated_daily_shares}


def daily_volume(ticker, start, end, key=None):
    """Per-session CONSOLIDATED daily volume {date: shares} from Polygon's daily aggregate
    (adjusted). This is the full tape total (lit + off-exchange) -- the denominator for
    off-exchange% on names outside the S&P slice (the cap-tier scan), where the browser has no stored
    daily. One call covers the whole window (window-independent). Settled for days >=1-2 old."""
    ck = (ticker, start, end)
    if ck in _DAILY_CACHE:
        return _DAILY_CACHE[ck]
    poly = ticker.replace("-", ".")
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/day/{start}/{end}"
           f"?adjusted=true&sort=asc&limit=50000")
    out = {}
    while url:
        d = _get(url, key or _key())
        for r in d.get("results", []):
            out[_et(r["t"]).date().isoformat()] = r.get("v", 0)
        url = d.get("next_url")
    _DAILY_CACHE[ck] = out
    return out


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    import sys
    r = bars_range(sys.argv[1], sys.argv[2], sys.argv[3])
    print(len(r), "bars (regular session)")
    if r:
        print("first", _et(r[0]["t"]).isoformat(), "last", _et(r[-1]["t"]).isoformat())
