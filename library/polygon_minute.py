"""THE MINUTE STORE'S SOURCE (2026-10-02: the store layer only - it fetches and caches Polygon's 1-minute bars RAW, as traded, by the
label a ticker carries; every reader reads a SECURITY's minutes through candles.py, which maps the security to its labels and applies
its splits; the one candle reducer and the per-session money flow live there).

Polygon 1-minute aggregates for a single ticker over a date range.

Powers the industry-standard volume profile (distribute each minute's volume across
its [low, high] into price bins) and, later, intraday candles. Fetched on demand and
cached per ticker-month on the shared cache: past months are immutable, the
current month is refreshed when the cache predates today. Key from ../.env, never printed.

  python polygon_minute.py NVDA 2026-01-01 2026-06-30   # ad-hoc pull/inspect
"""

import bisect
import datetime as dt
import json
import time
import os
import urllib.request
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
from pathlib import Path

import candles_archive as _arc       # the candle archive (2026-10-08): every reply kept as sent
import exchange_time as XT           # every exchange-time fact (2026-10-02): no converter of the store's own
import minute_store as _mstore       # the minute store (minute_store.py: exact 64-bit cells)
import polygon_fetch as pf                       # THE Polygon client and key (2026-10-03: this module's own copies, without the retry, removed)
from paths import MINUTE as CACHE    # per-machine minute cache dir (holds the minute store: its blob + manifest)

ROOT = Path(__file__).resolve().parent.parent


def _month_bounds(y, m):
    a = dt.date(y, m, 1)
    b = (dt.date(y + 1, 1, 1) if m == 12 else dt.date(y, m + 1, 1)) - dt.timedelta(days=1)
    return a.isoformat(), b.isoformat()


def _fetch_month(ticker, y, m, key):
    """A month's 1-minute candles asked of Polygon (polygon_fetch.candles: RAW, as traded - the candle layer applies the security's splits);
    the reply kept in the candle archive as sent (2026-10-08), its candles returned."""
    a, b = _month_bounds(y, m)
    reply = pf.candles("1minute", ticker.replace("-", "."), a, b, key)   # Polygon uses BRK.B not BRK-B
    _arc.add(reply)
    return pf.results(reply)


def month_bars(ticker, y, m, key, ix):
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

    Storage is the minute store (minute_store.py, exact 64-bit cells) — the per-ticker-
    month JSON cache is retired. Only the STORAGE changed; the complete-by-write-time freshness RULE
    is byte-for-byte the same (a segment is trusted only if it was WRITTEN after the last close it
    must contain), reading the segment's stored write-epoch instead of a file's st_mtime."""
    if _complete(ix, ticker, y, m):                  # read through the job's one look at the store (minute_store.Index)
        return ix.read(ticker, y, m)
    return _fetch_shared(ticker, y, m, key)


def _complete(ix, ticker, y, m):
    """A stored month is complete when it was written after the after-hours end of the month's last session that has finished by now,
    PLUS the feed's delay (a segment written 20:05 was once trusted forever while missing the 19:45-20:00 tail) - the calendar's
    sessions, early closes and holidays included (2026-10-02: the old rule used 20:30 on every calendar day, its own Eastern-time offset
    of today). Nothing settled in the month yet: complete (intra-session growth comes from /live)."""
    seg_mt = ix.mtime(ticker, y, m)
    if seg_mt is None:
        return False
    need = _settled_need(y, m)
    return need is None or int(seg_mt // 60) >= need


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
        now = _mstore.index()                                                # the store as of now: a month another request wrote since this job's look is read, never downloaded again
        if _complete(now, ticker, y, m):
            rows = now.read(ticker, y, m)
            fut.set_result(rows)
            return rows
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
    """The in-flight sharing, rigged: eight threads want the same month at once -> one download; a second month is its own. A month
    another request wrote after a job's look is read from the store, not downloaded again."""
    import time as _t
    calls = []
    store = {}

    class Look:                                                      # a look at the rig's store: what it held when taken
        def __init__(self):
            self.held = dict(store)

        def mtime(self, ticker, y, m):
            return self.held[(ticker, y, m)][0] if (ticker, y, m) in self.held else None

        def read(self, ticker, y, m):
            return self.held[(ticker, y, m)][1]
    orig = (globals()["_fetch_month"], _mstore.write_month, _mstore.index)
    def fake_fetch(ticker, y, m, key):
        calls.append((ticker, y, m)); _t.sleep(0.2); return [{"t": y * 100 + m}]
    globals()["_fetch_month"] = fake_fetch
    _mstore.write_month = lambda ticker, y, m, rows, mtime: store.__setitem__((ticker, y, m), (mtime, rows))
    _mstore.index = Look
    try:
        out = {}
        early = Look()                                               # a job's look, taken before anything was stored
        def want(i, m):
            out[i] = month_bars("RIG", 2025, m, "k", early)
        ths = [threading.Thread(target=want, args=(i, 1 if i < 8 else 2)) for i in range(9)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        ok1 = calls.count(("RIG", 2025, 1)) == 1 and calls.count(("RIG", 2025, 2)) == 1 and all(out[i] == [{"t": 202501}] for i in range(8)) and out[8] == [{"t": 202502}]
        print(("PASS " if ok1 else "FAIL ") + "eight requests for one month = one download, all served; another month is its own download", calls)
        ok2 = not _INFLIGHT
        print(("PASS " if ok2 else "FAIL ") + "the registry is empty afterwards")
        n0 = len(calls)
        again = month_bars("RIG", 2025, 1, "k", early)               # the job's look predates the write: the store is asked again before a download
        ok3 = again == [{"t": 202501}] and len(calls) == n0
        print(("PASS " if ok3 else "FAIL ") + "a month another request stored after this job's look is read from the store, not downloaded again")
        print("RESULT:", "ALL PASS" if ok1 and ok2 and ok3 else "FAILURES")
        return ok1 and ok2 and ok3
    finally:
        globals()["_fetch_month"], _mstore.write_month, _mstore.index = orig


FEED_DELAY = 30    # minutes: Polygon's minute feed trails the market (~15 min); a minute exists in the feed this long after it happened


def _settled_need(y, m, now_i=None):
    """The instant a (ticker, month) segment must have been written after to hold everything it should: the after-hours end of the
    month's last session that has finished (with the feed's delay) by now, plus that delay. None while no session of the month has."""
    cal = XT.Calendar.xnys()
    now_i = XT.inst(XT.now()) if now_i is None else now_i
    pre = "%04d-%02d" % (y, m)
    need = None
    for d in cal.dates[bisect.bisect_left(cal.dates, pre):]:
        if not d.startswith(pre):
            break
        end = cal.parts(d)[3] + FEED_DELAY
        if end > now_i:
            break
        need = end
    return need


_TODAY_CACHE = {}   # ticker -> (fetch_epoch, today_iso, rows): today's not-yet-settled minutes, briefly cached
_TODAY_TTL = 30.0   # s — clients re-ask ~60s; a 30s server cache stays fresh yet caps API hits under concurrent /candles


def _fetch_today(ticker, key):
    """Today's (ET) 1-minute bars from Polygon (15-min delayed). Deliberately NOT written to
    the minute store — the immutable store holds only settled sessions; today's rows are re-fetched
    (briefly cached) until the month segment's write-time rule settles them."""
    today = XT.today()
    poly = ticker.replace("-", ".")
    url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/minute/{today}/{today}"
           f"?adjusted=false&sort=asc&limit=50000")                    # RAW, as traded
    rows = []
    while url:
        d = pf.get(url, key, timeout=90)
        rows += d.get("results", [])
        url = d.get("next_url")
    return rows


def today_rows(ticker, key=None):
    """Today's minutes — the tail of the minute source that the minute store can't hold yet. NOT a mode:
    bars_range overlays these whenever the asked window reaches today, so every consumer (intraday
    candles, session flow, later the server-side intraday indicators) simply sees all the bars that
    exist. The only clock-awareness is fetch economy: outside the hours when new bars can arrive
    (a session day's pre-market start -> its after-hours end + the feed's delay, early closes and holidays
    by the calendar), nothing new exists to ask for — return [] without an API call."""
    cal = XT.Calendar.xnys()
    today = XT.today()
    now_i = XT.inst(XT.now())
    if not cal.has(today) or not (cal.parts(today)[0] <= now_i < cal.parts(today)[3] + FEED_DELAY):
        return []
    ent = _TODAY_CACHE.get(ticker)
    now = time.time()
    if ent and ent[1] == today and (now - ent[0]) < _TODAY_TTL:
        return ent[2]
    try:
        rows = _fetch_today(ticker, key or pf.key())
    except Exception:
        rows = ent[2] if (ent and ent[1] == today) else []   # transient feed error: keep the last good rows, never fail the candle
    _TODAY_CACHE[ticker] = (now, today, rows)
    return rows


def rth_rows(rows, start, end, cal=None):
    """THE REGULAR SESSION'S ROWS (the calendar's: its open to its close, early closes included) of chronological minute rows, for the
    sessions dated start .. end: the sessions walked in order beside the rows, one comparison a row (2026-10-07: a per-row calendar lookup
    and date conversion cost ~1 s a month of a liquid name)."""
    import bisect as _bs
    cal = cal or XT.Calendar.xnys()
    k0, k1 = _bs.bisect_left(cal.dates, start), _bs.bisect_right(cal.dates, end)
    spans = [(cal.open(d), cal.close(d)) for d in cal.dates[k0:k1]]
    res, j, J = [], 0, len(spans)
    for r in rows:
        m = int(r.get("t", 0) // 60000)
        while j < J and spans[j][1] <= m:
            j += 1
        if j < J and spans[j][0] <= m:
            res.append(r)
    return res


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
    key = key or pf.key()
    s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    months, y, m = [], s.year, s.month
    while (y, m) <= (e.year, e.month):
        months.append((y, m)); m, y = (1, y + 1) if m == 12 else (m + 1, y)
    N = len(months)
    parts_by_ym = {}
    if progress is not None:
        progress(0, N)
    ix = _mstore.index()                                            # ONE look at the store for the whole window (minute_store.Index)
    ex = ThreadPoolExecutor(max_workers=min(8, N))                   # months are I/O-bound; fetch concurrently (each caches its own file)
    try:
        futs = {ex.submit(month_bars, ticker, ym[0], ym[1], key, ix): ym for ym in list(reversed(months))}   # newest first: a shorter window's months land first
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
    if e >= XT.now().date():                                       # window reaches today -> the not-yet-settled tail is part of "all the bars there are"
        tr = today_rows(ticker, key)
        if tr:
            t0 = tr[0]["t"]
            n = len(out)
            while n > 0 and out[n - 1]["t"] >= t0:                  # cut any cached overlap of today's coverage (idempotent: today_rows covers from today's first bar)
                n -= 1
            out = out[:n] + tr                                      # today's rows pass through the same session filter below as cached ones
    if rth:
        return rth_rows(out, start, end)
    res = []
    cal = None
    for r in out:
        et = XT.at_ms(r.get("t", 0))
        if not (s <= et.date() <= e):
            continue
        if rth and cal.session_at(int(r.get("t", 0) // 60000)) is None:   # outside the exchange's session (an early close ends it at 13:00)
            continue
        res.append(r)
    return res


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    import sys
    r = bars_range(sys.argv[1], sys.argv[2], sys.argv[3])
    print(len(r), "bars (regular session)")
    if r:
        print("first", XT.at_ms(r[0]["t"]).isoformat(), "last", XT.at_ms(r[-1]["t"]).isoformat())
