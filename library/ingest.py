"""ONE INGEST — the single owner of "the local day store is complete from START through the newest
expected session".

`sync()` is idempotent and resumable and is called the same way at every launch and every five minutes:
it computes the sessions that must exist (the trading calendar), diffs them against the store, fetches
ONLY the missing ones (whole-market grouped daily from Polygon, a few in parallel, one atomic file per
session), re-settles the recent tail (late off-exchange volume lands after the close, so a session's
first capture is a preliminary undercount), and keeps the whole market's history split-adjusted (a
split after a session was fetched leaves that session's stored bars pre-split; Polygon's splits feed
says which names moved, the name's adjusted series is re-pulled and its rows patched). A cold machine is
~2,160 missing sessions, a hole in the middle is the hole, one session behind is 1, current is 0 — the
SAME code path, no cold-start branch; progress is real counts, and the report says what happened.

THE CALENDAR: SPY's daily bars are the anchor — a weekday with a SPY bar was a session (holidays have
none, and neither does a session Polygon has not posted yet: both simply are not in the calendar until
they are). Kept as a store fact (calendar.json), extended only when the newest expected weekday is past
its end. The browser's date axis is the DATASET's calendar = the store's sessions at build time.

Civility: at most PARALLEL grouped calls in flight; the calendar / an unposted session / the splits feed
are not re-asked more often than their cooldowns (a page load calls sync too). Nothing here raises for
a data problem — the report carries errors — but a fetcher that keeps failing aborts the pass early
(the next call retries), and the day files it did write are complete by construction.

`ORCHARD_LOCAL` relocates the store (paths.py); `fetch=` injects a fake fetcher (the selftest below).
"""

import datetime as dt
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build/sync under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import daystore as ds
import factstore as fs
import polygon_fetch as pf
from paths import DAYS, REF, MEMBERS, fact_file, fact_ticker

START = "2018-01-01"
ANCHOR = "SPY"                                  # the calendar anchor
ET = ZoneInfo("America/New_York")               # the 4pm close is Eastern — DST-aware (a fixed UTC-4 flips the target an hour early all winter)
PARALLEL = 8                                    # grouped-daily calls in flight (the paid plan has no cap; be civil)
CAL_COOLDOWN = 120                              # s: don't re-ask for the calendar / an unposted session more often (F5-heavy sessions)
RESETTLE_WINDOW = 7                             # sessions of tail to re-pull & overwrite (late volume settles within ~1-2; 7 is safe margin)
RESETTLE_COOLDOWN = 3600                        # s: hourly re-check catches the settle without re-hitting Polygon every page load
SPLITS_COOLDOWN = 3600                          # s: the splits feed is asked hourly
SPLITS_MARGIN_DAYS = 3                          # re-ask a little behind the cursor: Polygon can post a split record late
SPLITS_GIVEUP = 48                              # hourly attempts (~2 trading days) before a split whose adjustment never shows in Polygon's series is abandoned (in the ledger AND the status)
SPLIT_SETTLE_DAYS = 3                           # a session file fetched this many days after a split's execution date is trusted to be re-based (Polygon can lag by a day)
ABORT_AFTER = 5                                 # consecutive fetch failures that end this pass (network down: don't hammer 2,000 calls)
FACTS_REFRESH_DAYS = 30                         # an ACTIVE name's reference record is re-fetched after this long (share counts move on buybacks/offerings; Polygon updates from filings)

_lock = threading.Lock()                        # one sync at a time per process
_unposted = {}                                  # (root, date) -> last attempt: a session Polygon had no bars for yet


# ---------------------------------------------------------------- the fetcher --------------------------------
class Polygon:
    """The real fetcher: four questions asked of Polygon. A fake with the same four methods drives the selftest."""

    def __init__(self, key=None):
        self.key = key or pf._key()

    def _pages(self, url):
        rows = []
        while url:
            d = pf._get(url, self.key)
            rows += d.get("results", []) or []
            url = d.get("next_url")
        return rows

    def anchor_sessions(self, fr, to):
        """The anchor's daily bars in [fr, to] -> sorted session dates (a bar's UTC day is its session)."""
        rows = self._pages(f"https://api.polygon.io/v2/aggs/ticker/{ANCHOR}/range/1/day/{fr}/{to}?adjusted=true&limit=50000")
        return sorted({_ms_day(r["t"]) for r in rows})

    def grouped(self, date):
        """The whole US market for one session (grouped daily, split-adjusted as of now); [] if not posted."""
        d = pf._get(f"https://api.polygon.io/v2/aggs/grouped/locale/us/market/stocks/{date}?adjusted=true", self.key)
        return d.get("results", []) or []

    def splits(self, since):
        """Split records with execution_date >= since: [{ticker, execution_date, split_from, split_to, id}]."""
        return self._pages(f"https://api.polygon.io/v3/reference/splits?execution_date.gte={since}&limit=1000&order=asc&sort=execution_date")

    def reference(self, ticker):
        """One name's reference facts (dash-form ticker in, e.g. BRK-B): the detail endpoint for a live listing; a
        delisted name 404s there, so its name/type come from the list endpoint with active=false (no share count
        or SIC in the list view -> null: a real unknown). Returns Polygon's raw result dict ({} when unknown) +
        whether the detail endpoint answered (active)."""
        import urllib.error
        poly = ticker.replace("-", ".")
        try:
            r = pf._get(f"https://api.polygon.io/v3/reference/tickers/{poly}", self.key).get("results") or {}
        except urllib.error.HTTPError as e:
            if e.code != 404:                          # 404 = not a live listing (delisted, or a warrant/unit/preferred suffix the detail endpoint doesn't serve): ask the list view
                raise
            r = {}
        if r:
            return r, True
        try:
            rs = pf._get(f"https://api.polygon.io/v3/reference/tickers?ticker={poly}&active=false&limit=1", self.key).get("results") or []
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            rs = []
        return (rs[0] if rs else {}), False            # {} = Polygon knows nothing about this symbol: an honest all-null record, written once (never re-asked)

    def splits_of(self, ticker):
        """Every split filed under one ticker, oldest first: [{execution_date, split_from, split_to}] (identity.py re-bases the
        earlier labels of a renamed security by the ones filed under its later label)."""
        return self._pages(f"https://api.polygon.io/v3/reference/splits?ticker={ticker.replace('-', '.')}&limit=1000&order=asc&sort=execution_date")

    def identity(self, ticker, date):
        """WHO THIS TICKER WAS ON A DATE (identity.py, 2026-09-22): Polygon's detail record as of that day - the security's id
        (composite_figi), the company number (cik), the name. {} = the source does not know the ticker on that date."""
        import urllib.error
        try:
            return pf._get(f"https://api.polygon.io/v3/reference/tickers/{ticker.replace('-', '.')}?date={date}", self.key).get("results") or {}
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            return {}

    def series(self, ticker):
        """One name's full adjusted daily history START..today -> {date: bar} (the authoritative post-split values)."""
        rows = self._pages(f"https://api.polygon.io/v2/aggs/ticker/{ticker}/range/1/day/{START}/{dt.date.today().isoformat()}?adjusted=true&limit=50000")
        return {_ms_day(r["t"]): r for r in rows}


def _ms_day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def latest_expected_session(now_utc=None):
    """Most recent weekday whose US close (~4pm ET) has passed — holiday-blind on purpose: the calendar
    (SPY's bars) decides whether that weekday was a session; until it appears there the store is simply
    'awaiting' it."""
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    et = now.astimezone(ET)
    d = et.date()
    if et.hour < 16:
        d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


# ---------------------------------------------------------------- the store's sidecars ------------------------
def _read_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p, obj):
    p = Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, p)


def calendar(root=None):
    """The store's calendar fact: {"anchor", "start", "sessions"}, plus "checked" from its bookkeeping sidecar
    (calendar_checked.json: WHEN it was last asked). Never inside the fact: the fact's mtime is the dataset's
    rebuild trigger (refresh.dataset_stale), and a no-change re-ask must not move it - 2026-09-08, a holiday
    target Polygon never posts re-wrote the fact every pass, rebuilt the dataset every ~5 min (~1 min of CPU
    each), and orphaned every cached world tree (a play paid ~25 s on the frame after each rebuild)."""
    root = Path(root or DAYS)
    c = _read_json(root / "calendar.json", {})
    bk = _read_json(root / "calendar_checked.json", {})
    return {"anchor": c.get("anchor", ANCHOR), "start": START, "sessions": [d for d in c.get("sessions", []) if d >= START],
            "checked": bk.get("checked")}


def store_status(root=None, target=None):
    """What IS (derived, never asserted): expected sessions vs present, the missing list, the store's through-date."""
    root = Path(root or DAYS)
    cal = calendar(root)
    present = ds.sessions_present(root)
    pset = set(present)
    missing = [d for d in cal["sessions"] if d not in pset]
    stray = sorted(pset - set(cal["sessions"]))         # day files the calendar does not name (a converted store before its first calendar fetch): still real sessions
    led = _read_json(root / "splits.json", {})
    abandoned = sorted(s["ticker"] for s in led.get("abandoned", {}).values())   # a split whose adjustment never showed: that name's history may be un-adjusted — a visible data fact
    return {"expected": len(cal["sessions"]), "present": len(present), "missing": missing, "stray": len(stray),
            "splits_abandoned": abandoned, "splits_pending": len(led.get("pending", {})),
            "through": present[-1] if present else None,
            "calendar_through": cal["sessions"][-1] if cal["sessions"] else None,
            "calendar_checked": cal["checked"],
            "target": str(target or latest_expected_session())}


def sessions(root=None):
    """The complete, ordered session list a build may rely on — raises StoreIncomplete when it may not."""
    st = store_status(root)
    if st["expected"] == 0:
        raise StoreIncomplete("the day store has no calendar yet (ingest.sync() has not run)", [])
    if st["missing"]:
        raise StoreIncomplete(f"the day store is missing {len(st['missing'])} of {st['expected']} sessions ({st['missing'][0]}..{st['missing'][-1]})", st["missing"])
    return calendar(root)["sessions"]


class StoreIncomplete(Exception):
    """The store cannot be built from: it lacks sessions the calendar names. Carries the list."""

    def __init__(self, msg, missing):
        super().__init__(msg)
        self.missing = list(missing)


def _tickers_index(root, fresh=()):
    """The store's ticker union (DASH form, e.g. BRK-B — the app's/ref's spelling), kept in tickers.json beside the
    day files and extended incrementally with the sessions that just landed; recomputed from every day file when
    it is missing or out of step with the store (a converted store, a deleted index)."""
    root = Path(root or DAYS)
    present = ds.sessions_present(root)
    idx = _read_json(root / "tickers.json", {"sessions": 0, "tickers": []})
    if idx["sessions"] + len(fresh) != len(present) or not idx["tickers"]:
        tk = {t.replace(".", "-") for t in ds.all_tickers(root, present)}     # the slow path: every header once
    else:
        tk = set(idx["tickers"])
        for d in fresh:
            try:
                _, dtk, _ = ds.read_day(d, root)
                tk.update(t.replace(".", "-") for t in dtk)
            except FileNotFoundError:
                pass
    idx = {"sessions": len(present), "through": present[-1] if present else None, "tickers": sorted(tk)}
    _write_json(root / "tickers.json", idx)
    return idx["tickers"]


def _record(raw, active, now):
    """THE reference record — one source (Polygon reference), the raw facts the dataset derives from and nothing else:
    name, type, weighted_shares (Polygon's company-level count across every class, incl. non-float — populated for
    ~6k issuers), class_shares (this listing's own count — the whole for a single-class issuer or a fund), cik, sic,
    active (the detail endpoint answered), fetched. The dataset's `shares` is DERIVED from the two counts by ONE
    function (dataset_meta.company_shares): weighted when Polygon computed it, else the listing's own count."""
    return {"name": raw.get("name"), "type": raw.get("type"),
            "weighted_shares": raw.get("weighted_shares_outstanding"), "class_shares": raw.get("share_class_shares_outstanding"),
            "cik": raw.get("cik"), "sic": raw.get("sic_code"), "active": bool(active),
            "fetched": now.isoformat(timespec="seconds")}


def ensure_members_mirror(root=None):
    """0. THE CURATED FILES: data/sp500_members.csv + data/sp500_changes.csv (git — S&P membership, its add/remove
    history, GICS; the one source nobody sells) are MIRRORED into the store, sha-stamped, so every reader (the build,
    sp500_universe, the studies) reads the store and never the repo file — the same source -> store road as a vendor
    payload. Re-copied only when the repo file changed (a refreshed membership list lands with the next pass)."""
    import hashlib
    import shutil
    root = Path(root or DAYS)
    src = Path(__file__).resolve().parent / "data"
    dst = root.parent / "cache" / "members" if root != Path(DAYS) else MEMBERS
    dst.mkdir(parents=True, exist_ok=True)
    meta = _read_json(dst / "meta.json", {})
    changed = False
    for fn in ("sp500_members.csv", "sp500_changes.csv"):
        f = src / fn
        if not f.exists():
            continue
        sha = hashlib.sha1(f.read_bytes()).hexdigest()
        if meta.get(fn) != sha or not (dst / fn).exists():
            tmp = dst / (fn + ".tmp")
            shutil.copyfile(f, tmp)
            os.replace(tmp, dst / fn)
            meta[fn] = sha
            changed = True
    if changed:
        meta["mirrored"] = dt.datetime.now().isoformat(timespec="seconds")
        _write_json(dst / "meta.json", meta)
    return changed


def fact_universe():
    """The names whose EDGAR facts the ingest OWNS (earnings dates, quarterly filings): the survivorship-free S&P
    universe (every point-in-time member) + the watchlist names — what the cross-sectional views read
    (the S&P treemap's P/E, the EPS bars of every chartable saved name). EDGAR payloads are heavy (a large filer's
    companyfacts runs to megabytes), so the whole 24k-name market is NOT swept: a name outside this set is fetched on
    view (edgar_fin.ensure_quarters through viz/fundq) — the same writer, a different trigger."""
    import sp500_universe as spu
    names = set(spu.universe())
    here = Path(__file__).resolve().parent
    for fn in ("watchlist.txt",):
        p = here / fn
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                s = line.split("#", 1)[0].strip().upper().replace(".", "-")
                if s:
                    names.add(s)
    return sorted(names)


def edgar_status(universe=None):
    """What IS for the EDGAR stores over the fact universe (derived): expected, present, missing for earnings dates
    and quarterly filings."""
    from paths import EARN, QUARTERS
    import earnings
    u = [t for t in (universe if universe is not None else fact_universe()) if earnings.cik_of(t) is not None]   # a name without a filer id (a fund, a foreign listing) has no EDGAR facts to expect - it is not "missing"
    e, q = fs.status(EARN, u), fs.status(QUARTERS, u)
    return {"expected": len(u), "earn_present": e["present"], "earn_missing": e["missing"],
            "quarters_present": q["present"], "quarters_missing": q["missing"],
            "missing_first": (e["missing_first"] or q["missing_first"])}


def facts_status(root=None, ref=None):
    """What IS for the reference facts (derived): expected = the store's ticker union, present = records on disk,
    missing = the diff. Staleness (active records older than FACTS_REFRESH_DAYS) is judged inside the sync pass,
    where reading every stamp once is cheap; here only the cheap set arithmetic."""
    root = Path(root or DAYS)
    ref = Path(ref or REF)
    idx = _read_json(root / "tickers.json", {"sessions": 0, "tickers": []})
    return dict(fs.status(Path(ref), idx["tickers"]), index_sessions=idx["sessions"])


def _fetch_ref(fetch, t, ref, now):
    """One name's reference record, through the fact-store contract (factstore): a name Polygon knows nothing
    about (neither endpoint returns a result) is an ABSENCE - stored once, counted as present, never re-asked."""
    raw, active = fetch.reference(t)
    rec = _record(raw, active, now)
    if not raw:
        return fs.write_absent(ref, t, "polygon-unknown", rec, now)
    return fs.write(ref, t, rec, now)


def _sync_facts(fetch, root, ref, now, progress, rep, fresh):
    """5. THE FACTS: make the reference store complete for every name the day store knows (and refresh the active
    names' records after FACTS_REFRESH_DAYS) — the same contract prices got: expected − present = the work,
    a few in flight, one atomic file each, resumable, progress in real counts, consecutive failures abort the pass."""
    tickers = _tickers_index(root, fresh)
    present = {fact_ticker(f) for f in os.listdir(ref) if f.endswith(".json") and not f.startswith("_")} if ref.exists() else set()   # the index is bookkeeping, not a record
    missing = [t for t in tickers if t not in present]
    stale = []
    for t in tickers:                                                 # once per pass: every stamp (the status never does this)
        if t in present:
            try:
                r = json.loads(fact_file(ref, t).read_text())
            except (OSError, ValueError):
                stale.append(t)                                       # unreadable -> re-fetch
                continue
            if r.get("active", True) and _due(fs.checked_at(ref, t), now, FACTS_REFRESH_DAYS * 86400):   # WHEN it was last checked lives beside the facts (2026-09-08), never in the record
                stale.append(t)                                       # a delisted name never changes: fetched once, never again
    todo = missing + stale
    fx = {"expected": len(tickers), "present": len(tickers) - len(missing), "missing": len(missing), "stale": len(stale),
          "fetched": 0, "errors": 0}
    total = len(todo)
    if progress is not None:
        progress(0, total, "facts")
    if todo:
        done = 0
        consecutive = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_fetch_ref, fetch, t, ref, now): t for t in todo}
            for f in as_completed(futs):
                t = futs[f]
                try:
                    f.result()
                    fx["fetched"] += 1
                    consecutive = 0
                except Exception as e:
                    fx["errors"] += 1
                    if fx["errors"] <= 3:
                        rep["errors"].append(f"ref {t}: {str(e)[:120]}")
                    consecutive += 1
                    if consecutive >= ABORT_AFTER and not rep["aborted"]:
                        rep["aborted"] = True
                        for g in futs:
                            g.cancel()
                done += 1
                if progress is not None:
                    progress(done, total, "facts")
        if fx["fetched"]:
            rep["changed"] = True
    fs.flush_checked(ref)                                             # the pass's bookkeeping lands once, beside the facts
    fx["present"] = sum(1 for t in tickers if fact_file(ref, t).exists())
    fx["missing"] = len(tickers) - fx["present"]
    return fx


def _due(stamp, now, cooldown):
    """Is `stamp` older than `cooldown`? Tolerant of a stamp that carries a zone (naive local is the store
    convention, but a parser whose failure ABORTS a whole sync step must never be the brittle part)."""
    if not stamp:
        return True
    try:
        t = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if t.tzinfo is not None:
            t = t.astimezone().replace(tzinfo=None)
        return (now - t).total_seconds() >= cooldown
    except ValueError:
        return True


# ---------------------------------------------------------------- sync ------------------------------------------
def sync(progress=None, root=None, fetch=None, now=None, target=None, ref=None):
    """Make the store complete through the newest expected session AND the reference facts complete for every
    name it knows; return the report. `progress(done, total, phase)` with phase "sessions" | "facts". Never raises
    for data/network trouble (the report's `errors` carries it); a concurrent call returns {"busy": True}."""
    if not _lock.acquire(blocking=False):
        return {"busy": True}
    try:
        root = Path(root or DAYS)
        if ref is None:                                             # the reference store lives beside the day store: <local>/days <-> <local>/cache/ref (a rig's temp root gets its own)
            ref = REF if root == Path(DAYS) else root.parent / "cache" / "ref"
        return _sync(progress, root, fetch, now or dt.datetime.now(), target or latest_expected_session(), Path(ref))
    finally:
        _lock.release()


def _sync(progress, root, fetch, now, target, ref_root):
    root.mkdir(parents=True, exist_ok=True)
    fetch = fetch or Polygon()
    rep = {"target": str(target), "fetched": 0, "unposted": [], "errors": [], "resettled": 0, "splits": [],
           "changed": False, "aborted": False, "started": now.isoformat(timespec="seconds")}
    ds.clean_temps(root)
    try:
        if ensure_members_mirror(root):
            rep["changed"] = True                                     # a refreshed membership list -> the dataset rebuilds (in_sp / gics)
    except Exception as e:
        rep["errors"].append(f"members mirror: {str(e)[:160]}")

    # 1. THE CALENDAR: extend when the newest expected weekday is past its end (or it has never been fetched).
    cal = calendar(root)
    if (not cal["sessions"] or cal["sessions"][-1] < str(target)) and _due(cal["checked"], now, CAL_COOLDOWN):
        fr = START if not cal["sessions"] else (dt.date.fromisoformat(cal["sessions"][-1]) + dt.timedelta(days=1)).isoformat()
        try:
            new = [d for d in fetch.anchor_sessions(fr, str(target)) if START <= d <= str(target)]
            grown = sorted(set(cal["sessions"]) | set(new))
            if grown != cal["sessions"]:                                  # the FACT changed: write it, and only then (its mtime rebuilds the dataset)
                cal["sessions"] = grown
                _write_json(root / "calendar.json", {k: v for k, v in cal.items() if k != "checked"})
            _write_json(root / "calendar_checked.json", {"checked": now.isoformat(timespec="seconds")})   # bookkeeping beside the fact, never in it
        except Exception as e:
            rep["errors"].append(f"calendar ({ANCHOR}): {str(e)[:160]}")
    expected = cal["sessions"]

    # 2. THE DIFF, then fetch exactly the missing sessions (a few in flight), each an atomic file.
    present = set(ds.sessions_present(root))
    todo = [d for d in expected if d not in present and _due(_unposted.get((str(root), d)), now, CAL_COOLDOWN)]
    total = len(todo)
    done = 0
    if progress is not None:
        progress(0, total, "sessions")
    fresh = set()
    if todo:
        consecutive = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_fetch_day, fetch, d, root, now): d for d in todo}
            for f in as_completed(futs):
                d = futs[f]
                try:
                    if f.result():
                        rep["fetched"] += 1
                        rep["changed"] = True
                        fresh.add(d)
                    else:
                        rep["unposted"].append(d)                # SPY has a bar but grouped has none yet: ask again after the cooldown
                        _unposted[(str(root), d)] = now.isoformat(timespec="seconds")
                    consecutive = 0
                except Exception as e:
                    rep["errors"].append(f"{d}: {str(e)[:120]}")
                    consecutive += 1
                    if consecutive >= ABORT_AFTER and not rep["aborted"]:
                        rep["aborted"] = True
                        for g in futs:
                            g.cancel()
                done += 1
                if progress is not None:
                    progress(done, total, "sessions")
        rep["unposted"].sort()

    # 3. RE-SETTLE the recent tail (hourly): late off-exchange prints revise a session's volume upward for
    #    ~1-2 days after its close; the file is overwritten only when a cell actually changed.
    settle = _read_json(root / "settle.json", {})
    present = set(ds.sessions_present(root))
    recent = [d for d in expected[-RESETTLE_WINDOW:] if d in present and d not in fresh]
    if recent and not rep["aborted"] and _due(settle.get("last"), now, RESETTLE_COOLDOWN):
        errs = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_resettle_day, fetch, d, root, now): d for d in recent}
            for f in as_completed(futs):
                try:
                    if f.result():
                        rep["resettled"] += 1
                        rep["changed"] = True
                except Exception as e:
                    errs += 1
                    rep["errors"].append(f"resettle {futs[f]}: {str(e)[:120]}")
        if not errs:
            _write_json(root / "settle.json", {"last": now.isoformat(timespec="seconds"), "window": RESETTLE_WINDOW})

    # 4. SPLITS: keep the whole market's history adjusted as of now.
    if present and not rep["aborted"]:
        try:
            rep["splits"] = _sync_splits(fetch, root, now, sorted(present))
            if rep["splits"]:
                rep["changed"] = True
        except Exception as e:
            rep["errors"].append(f"splits: {str(e)[:160]}")

    # 5. THE FACTS: the reference record of every name the store knows — once the sessions are complete (the
    #    expected set is the store's ticker union, which is not final until the sessions are), never on an
    #    aborted pass (the network is down).
    st = store_status(root, target)
    rep["facts"] = None
    rep["earn"] = None
    rep["quarters"] = None
    if present and not st["missing"] and not rep["aborted"]:
        try:
            rep["facts"] = _sync_facts(fetch, root, ref_root, now, progress, rep, sorted(fresh))
        except Exception as e:
            rep["errors"].append(f"facts: {str(e)[:160]}")
    # 6./7. THE EDGAR FACTS for the fact universe (S&P point-in-time members + watchlist): earnings
    #    dates, then quarterly filings — after the reference records (they are where the CIK comes from), never
    #    on an aborted pass; each store under the same contract (expected − present = the work, atomic files,
    #    due-driven refresh, consecutive failures abort). Only the real fetcher does this (a rig's fake has no EDGAR).
    if present and not st["missing"] and not rep["aborted"] and rep["facts"] is not None and isinstance(fetch, Polygon):
        try:
            import earnings
            import edgar_fin
            u = fact_universe()
            rep["earn"] = earnings.sweep(u, progress=progress)
            if rep["earn"].get("fetched"):
                rep["changed"] = True
            if rep["earn"].get("aborted"):
                rep["aborted"] = True
            if not rep["aborted"]:
                rep["quarters"] = edgar_fin.sweep_quarters(u, progress=progress)
                if rep["quarters"].get("fetched"):
                    rep["changed"] = True
                if rep["quarters"].get("aborted"):
                    rep["aborted"] = True
        except Exception as e:
            rep["errors"].append(f"edgar: {str(e)[:160]}")
    rep.update(expected=st["expected"], present=st["present"], missing=len(st["missing"]), through=st["through"],
               finished=dt.datetime.now().isoformat(timespec="seconds"))
    return rep


def _fetch_day(fetch, date, root, now):
    """One session: grouped -> encode -> atomic file. False when Polygon has no bars for it yet."""
    bars = fetch.grouped(date)
    if not bars:
        return False
    tk, mat = ds.encode_bars(bars)
    ds.write_day(date, tk, mat, fetched=now.isoformat(timespec="seconds"), root=root)
    return True


def _resettle_day(fetch, date, root, now):
    """Re-pull one recent session; overwrite the file only if a cell changed. Returns whether it did."""
    bars = fetch.grouped(date)
    if not bars:
        return False
    tk, mat = ds.encode_bars(bars)
    try:
        _, tk0, mat0 = ds.read_day(date, root)
        if tk0 == tk and np.array_equal(mat0, mat):
            return False
    except (OSError, ValueError):
        pass
    ds.write_day(date, tk, mat, fetched=now.isoformat(timespec="seconds"), root=root)
    return True


# ---------------------------------------------------------------- splits ----------------------------------------
def _sync_splits(fetch, root, now, present):
    """Polygon's splits feed names the tickers whose past bars must be re-based; for each due split the
    name's adjusted series is re-pulled and, once the adjustment is visibly IN that series (a ratio check
    against the stored pre-split bar — Polygon can lag the execution date), the name's row is patched in
    EVERY session file from the authoritative series (idempotent; the day of the split is irrelevant to
    the patch, only to the trigger). Ledger (splits.json): cursor (how far the feed was read), applied /
    pending / abandoned by split id. Returns the ids applied this pass."""
    led = _read_json(root / "splits.json", {})
    applied = led.setdefault("applied", {})
    pending = led.setdefault("pending", {})
    abandoned = led.setdefault("abandoned", {})
    newest = present[-1]
    if _due(led.get("checked"), now, SPLITS_COOLDOWN):
        cursor = led.get("cursor")
        if cursor is None:
            cursor = now.date().isoformat()                       # a store whose every file was fetched now is adjusted as of now (the converter sets an earlier cursor for converted history)
        since = (dt.date.fromisoformat(cursor) - dt.timedelta(days=SPLITS_MARGIN_DAYS)).isoformat()
        for s in fetch.splits(since):
            sid = s.get("id") or f"{s['ticker']}@{s['execution_date']}"
            if sid in applied or sid in abandoned or sid in pending:
                continue
            if s["execution_date"] > newest:
                continue                                          # not due yet: the store has no session on/after it; the feed will name it again
            pending[sid] = {"ticker": s["ticker"], "execution_date": s["execution_date"], "split_from": s["split_from"],
                            "split_to": s["split_to"], "seen": now.isoformat(timespec="seconds"), "tries": 0}
        led["cursor"] = now.date().isoformat()
        led["checked"] = now.isoformat(timespec="seconds")
        _write_json(root / "splits.json", led)
    if not pending:
        return []
    patches = {}                                                  # ticker -> {date: int32 row}
    done_ids = []
    for sid, s in list(pending.items()):
        if not _due(s.get("last_try"), now, SPLITS_COOLDOWN):
            continue                                              # a 'not-yet' is re-judged hourly (a page load calls sync too): each try is a full series pull, and Polygon lags by hours, not minutes
        t = s["ticker"]
        ser = fetch.series(t)
        verdict = _adjustment_visible(s, ser, root, present)
        s["tries"] += 1
        s["last_try"] = now.isoformat(timespec="seconds")
        if verdict == "not-yet":
            if s["tries"] >= SPLITS_GIVEUP:
                s["note"] = "adjustment never appeared in Polygon's series"
                abandoned[sid] = pending.pop(sid)
            continue
        s["verdict"] = verdict
        if verdict == "applied":                                    # 'already' / 'nothing': recorded as done, no rows to touch
            rows = {}
            for d, b in ser.items():
                if d in present:
                    tk_, m_ = ds.encode_bars([dict(b, T=t)])
                    rows[d] = m_[0]
            if rows:
                patches.setdefault(t, {}).update(rows)
        done_ids.append(sid)
    if patches:
        _patch_rows(root, present, patches, now)
    for sid in done_ids:
        applied[sid] = pending.pop(sid)
        applied[sid]["applied"] = now.isoformat(timespec="seconds")
    _write_json(root / "splits.json", led)
    return done_ids


def _adjustment_visible(s, ser, root, present):
    """Judge one pending split against the store. A session file fetched well after the execution date
    (SPLIT_SETTLE_DAYS) is re-based by construction and is not a witness; among the rest the witness is the
    name's stored bar in the EARLIEST-fetched file (a store holds generations — a cold build at E+1, the
    hourly re-settled tail — and a re-based tail must not vouch for an un-based history). 'applied' when the
    re-pulled series shows the split's price factor against that bar (patch everything); 'not-yet' when the
    series still equals it AND the store is provably pre-split — a fetch before the execution date, or (a
    fetch on/just after it, when Polygon may not have re-based either source yet) the split day's own stored
    bar shows the raw ~1/r jump against the last bar before it; 'already' when it shows no jump, or when
    every stored bar before the split sits in a settled file; 'nothing' when the name has no stored bar in
    the 60 sessions before the split (a new listing / an OTC name outside the grouped set) or the series
    lacks the witness day."""
    t = s["ticker"]
    E = s["execution_date"]
    settled = (dt.date.fromisoformat(E) + dt.timedelta(days=SPLIT_SETTLE_DAYS)).isoformat()
    r = float(s["split_from"]) / float(s["split_to"])              # historical price factor (2-for-1: from=1,to=2 -> 0.5)
    before = [d for d in present if d < E]
    seen_any = False
    witness = None                                                  # (fetched, d, px): the name's stored bar in the EARLIEST-fetched candidate file — the one most likely still pre-split
    latest = None                                                   # (d, px): its last stored bar before E — the split day's neighbour, for the jump check
    for d in reversed(before[-60:]):
        try:
            hdr, tk, mat = ds.read_day(d, root)
        except (OSError, ValueError):
            continue
        i = _index(tk, t)
        if i is None:
            continue
        seen_any = True
        fetched = str(hdr.get("fetched") or "")[:10]
        px = int(mat[i, ds.FIELDS.index("px")])
        if fetched > settled or px == ds.NULL or px == 0:
            continue                                                # fetched well after the split: re-based by construction, not a witness
        if latest is None:
            latest = (d, px)
        if witness is None or fetched < witness[0]:                 # a store holds generations (a cold build, an hourly re-settled tail): judge the OLDEST fetch,
            witness = (fetched, d, px)                              # or a re-based tail would vouch for an un-based history
    if witness is None:
        return "already" if seen_any else "nothing"
    fetched, d, px = witness
    b = ser.get(d)
    if b is None or b.get("c") is None:
        return "nothing"
    q = round(b["c"] * ds.SCALES["px"]) / px
    if abs(q - r) <= 0.02 * max(r, 1e-9):
        return "applied"                                            # the series moved by the split's factor against the store: patch
    if abs(q - 1.0) > 0.02:
        return "applied"                                            # a further split in between: the series is Polygon's current truth either way
    if fetched < E:
        return "not-yet"                                            # a pre-split fetch the series still equals: Polygon has not re-based yet
    # fetched ON or just after the split day (a cold store built at E+1, or the re-pulled tail): pre- or post-application
    # is unknowable from the date alone — the split day's own bar decides: a raw jump of ~r against the last bar before it
    # (post/pre = the same factor a re-base would apply to history) means the store is NOT re-based (retry later); no jump means it already is
    e_px = None
    if E in present:
        try:
            _, tk2, mat2 = ds.read_day(E, root)
            j = _index(tk2, t)
            if j is not None and mat2[j, ds.FIELDS.index("px")] not in (ds.NULL, 0):
                e_px = int(mat2[j, ds.FIELDS.index("px")])
        except (OSError, ValueError):
            pass
    if e_px is None:
        return "not-yet"                                            # the split day has not landed: decide when it has
    jump = e_px / latest[1]
    return "not-yet" if abs(jump / r - 1.0) <= 0.25 else "already"


def _index(tickers, t):
    """Position of t in a sorted ticker index, or None."""
    import bisect
    i = bisect.bisect_left(tickers, t)
    return i if i < len(tickers) and tickers[i] == t else None


def _patch_rows(root, present, patches, now):
    """One pass over the store: replace the patched tickers' rows in every session that has them; a file is
    rewritten (atomically) only when a row actually changed. Returns the number of files rewritten."""
    n = 0
    for d in present:
        hdr, tk, mat = ds.read_day(d, root)
        new = None
        for t, rows in patches.items():
            row = rows.get(d)
            if row is None:
                continue
            i = _index(tk, t)
            if i is None:
                continue
            if not np.array_equal(mat[i], row):
                if new is None:
                    new = mat.copy()
                new[i] = row
        if new is not None:
            ds.write_day(d, tk, new, fetched=hdr.get("fetched"), source=hdr.get("source", "grouped") + "+split", root=root)
            n += 1
    return n


# ---------------------------------------------------------------- selftest ---------------------------------------
class _Fake:
    """A fetcher whose world is known by construction: a 12-session calendar, a 5-name market, values chosen
    to encode exactly. Records every call; can be told to raise after k grouped calls, to serve a session as
    'not posted', to bump a session's volume (settle), and to announce a split."""

    def __init__(self, sessions, tickers=("AAA", "BBB", "CCC", "DDD.E", "SPY")):
        self.sessions = list(sessions)
        self.tickers = list(tickers)
        self.calls = []
        self.fail_after = None
        self.unposted = set()
        self.bump = {}                                                # date -> volume delta on AAA
        self.split_list = []                                          # split records
        self.series_adjust = {}                                       # ticker -> factor applied to the series history before a date
        self.post_split = {}                                          # ticker -> {"from", "factor"}: raw post-split bars, history NOT re-based (Polygon lagging)
        self.n_grouped = 0

    def anchor_sessions(self, fr, to):
        self.calls.append(("cal", fr, to))
        return [d for d in self.sessions if fr <= d <= to]

    def bar(self, t, d, raw=False):
        """The world's bar for (t, d) — split-adjusted like Polygon's (grouped AND per-ticker series agree) unless raw."""
        i = self.sessions.index(d) + 1
        j = self.tickers.index(t) + 1
        base = float(j * 10 + i)                                      # e.g. AAA d1 = 11.0
        b = {"T": t, "o": base, "h": base + 0.5, "l": base - 0.5, "c": base + 0.25, "v": float(1000 * j * i + self.bump.get(d, 0) * (t == "AAA")),
             "vw": None if t == "CCC" else base + 0.1, "n": j * i}
        adj = self.series_adjust.get(t)
        if adj and not raw and d < adj["before"]:
            for k in ("o", "h", "l", "c", "vw"):
                if b[k] is not None:
                    b[k] = round(b[k] * adj["factor"], 3)
            b["v"] = b["v"] / adj["factor"]
        ps = self.post_split.get(t)                                   # a split Polygon has NOT re-based yet: raw post-split bars from the split day on, history untouched
        if ps and not raw and d >= ps["from"]:
            for k in ("o", "h", "l", "c", "vw"):
                if b[k] is not None:
                    b[k] = round(b[k] * ps["factor"], 3)
            b["v"] = b["v"] / ps["factor"]
        return b

    def grouped(self, date):
        self.calls.append(("grouped", date))
        self.n_grouped += 1
        if self.fail_after is not None and self.n_grouped > self.fail_after:
            raise RuntimeError("network down (rigged)")
        if date in self.unposted:
            return []
        return [self.bar(t, date) for t in self.tickers]

    def splits(self, since):
        self.calls.append(("splits", since))
        return [s for s in self.split_list if s["execution_date"] >= since]

    def series(self, ticker):
        self.calls.append(("series", ticker))
        return {d: self.bar(ticker, d) for d in self.sessions}

    def reference(self, ticker):
        self.calls.append(("ref", ticker))
        if self.fail_after is not None and len([c for c in self.calls if c[0] == "ref"]) > self.fail_after:
            raise RuntimeError("network down (rigged)")
        pt = ticker.replace("-", ".")
        j = self.tickers.index(pt) + 1 if pt in self.tickers else 0
        if ticker == "CCC":                                           # rigged delisted: only the list view answers (name/type, no shares)
            return {"name": "C Corp (delisted)", "type": "CS"}, False
        return {"name": f"{ticker} Inc.", "type": "CS" if ticker != "SPY" else "ETF", "weighted_shares_outstanding": 1e6 * j,
                "share_class_shares_outstanding": 1e6 * j, "cik": f"{j:010d}", "sic_code": "7372"}, True


def _selftest():
    import shutil
    import tempfile
    fails = []
    S = [f"2020-01-{d:02d}" for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17)]
    now = dt.datetime(2020, 1, 17, 18, 0, 0)
    tgt = dt.date(2020, 1, 17)
    td = Path(tempfile.mkdtemp(prefix="orchard-ingest-"))
    root = td / "days"
    try:
        # (a) empty store -> exactly the calendar's sessions are requested, all land
        fk = _Fake(S)
        prog = []
        rep = sync(progress=lambda d, t, ph: prog.append((d, t)) if ph == "sessions" else None, root=root, fetch=fk, now=now, target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != S:
            fails.append(f"empty store requested {len(got)} sessions, not the calendar's {len(S)}")
        if rep["fetched"] != 12 or rep["missing"] != 0 or rep["through"] != S[-1] or not rep["changed"]:
            fails.append(f"cold report wrong: {rep}")
        if prog[0] != (0, 12) or prog[-1] != (12, 12) or len(prog) != 13:
            fails.append(f"progress counts wrong: {prog[:2]}..{prog[-1]} ({len(prog)} ticks)")
        if ds.sessions_present(root) != S:
            fails.append("store != calendar after the cold sync")
        st = store_status(root, tgt)
        if st["missing"] or st["present"] != 12 or st["expected"] != 12:
            fails.append(f"store_status after cold sync: {st}")
        # settle marker was written on the cold pass? recent had no non-fresh sessions -> no settle; second sync now: settle due -> re-requests the last 7 that exist
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != S[-RESETTLE_WINDOW:] or rep["resettled"] != 0 or rep["changed"]:
            fails.append(f"re-settle should re-request exactly the last {RESETTLE_WINDOW} and change nothing: {got} / {rep['resettled']}")
        # (b) a hole in the middle: only {d3, d7} are requested; the settle is within its cooldown so nothing else is
        (root / f"{S[2]}.bin").unlink(); (root / f"{S[6]}.bin").unlink()
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=2), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != [S[2], S[6]] or rep["fetched"] != 2:
            fails.append(f"hole: requested {got}, fetched {rep['fetched']}")
        # (c) interrupted run: the fetcher dies after 4 grouped calls -> only complete files exist, no temps; the next run asks exactly the rest.
        # ONE worker for this pass: the abort counts CONSECUTIVE failures in completion order, and with 8 workers the four slow
        # successes (each writes a file) land at thread-dependent moments among the eight instant failures - a success inside the
        # run resets the count and the pass ends un-aborted (1 green run in 6 on either version, 2026-09-08). Sequential = submission order.
        shutil.rmtree(root)
        fk = _Fake(S); fk.fail_after = 4
        par = globals()["PARALLEL"]; globals()["PARALLEL"] = 1
        try:
            rep = sync(root=root, fetch=fk, now=now, target=tgt)
        finally:
            globals()["PARALLEL"] = par
        have = ds.sessions_present(root)
        if len(have) != 4 or list(root.glob("*.tmp")) or not rep["errors"] or not rep["aborted"]:
            fails.append(f"interrupted: {len(have)} files, temps={list(root.glob('*.tmp'))}, errors={len(rep['errors'])}, aborted={rep['aborted']}")
        for d in have:                                                # every file that exists decodes and is the right session
            hdr, tk, mat = ds.read_day(d, root)
            if hdr["date"] != d or tk != sorted(fk.tickers):
                fails.append(f"interrupted: file {d} is not a complete session")
        fk.fail_after = None; fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=CAL_COOLDOWN + 1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != [d for d in S if d not in have] or rep["missing"] != 0:
            fails.append(f"resume requested {got} instead of the {12 - len(have)} remaining")
        # (d) unposted: SPY has the bar, grouped is empty -> not written, reported, re-asked only after the cooldown
        shutil.rmtree(root)
        fk = _Fake(S); fk.unposted = {S[-1]}
        rep = sync(root=root, fetch=fk, now=now, target=tgt)
        if rep["unposted"] != [S[-1]] or rep["missing"] != 1 or (root / f"{S[-1]}.bin").exists() or rep["through"] != S[-2]:
            fails.append(f"unposted session mishandled: {rep}")
        fk.calls.clear()
        sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=10), target=tgt)
        if any(c == ("grouped", S[-1]) for c in fk.calls):
            fails.append("an unposted session was re-asked inside its cooldown")
        fk.unposted = set(); fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=CAL_COOLDOWN + 1), target=tgt)
        if rep["fetched"] != 1 or rep["missing"] != 0:
            fails.append(f"unposted session did not land after the cooldown: {rep}")
        # (e) settle: a bumped volume in the tail is re-pulled and overwritten atomically; the file's ints change exactly there
        fk.bump = {S[-3]: 5000}; fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=RESETTLE_COOLDOWN + CAL_COOLDOWN + 2), target=tgt)
        _, tk, mat = ds.read_day(S[-3], root)
        v = mat[tk.index("AAA"), ds.FIELDS.index("vol")]
        if rep["resettled"] != 1 or v != round((1000 * 1 * (S.index(S[-3]) + 1) + 5000) / 1e4) or not rep["changed"]:
            fails.append(f"settle: resettled={rep['resettled']} AAA vol int={v}")
        # (f) day-file round trip on this market incl. NULL vw for CCC
        _, tk, mat = ds.read_day(S[0], root)
        tk2, mat2 = ds.encode_bars([fk.bar(t, S[0]) for t in fk.tickers])
        if tk != tk2 or not np.array_equal(mat, mat2) or mat[tk.index("CCC"), ds.FIELDS.index("vw")] != ds.NULL:
            fails.append("stored day != direct encode of the same bars")
        # (g) splits: a 2-for-1 on BBB executed on S[10]; the series shows halved history -> every BBB row before is patched; ledger applied; second pass does not refetch
        for d in S[:10]:                                              # the history was fetched BEFORE the split (the real shape: a converted / older store)
            hdr, tk, mat = ds.read_day(d, root)
            ds.write_day(d, tk, mat, fetched="2020-01-10T20:00:00", root=root)
        fk.split_list = [{"id": "SPLIT1", "ticker": "BBB", "execution_date": S[10], "split_from": 1, "split_to": 2}]
        fk.series_adjust = {"BBB": {"before": S[10], "factor": 0.5}}
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN), target=tgt)
        if rep["splits"] != ["SPLIT1"]:
            fails.append(f"split not applied: {rep['splits']} errors={rep['errors']}")
        _, tk, mat = ds.read_day(S[0], root)
        want = round(fk.bar("BBB", S[0], raw=True)["c"] * 0.5 * 1000)
        if mat[tk.index("BBB"), ds.FIELDS.index("px")] != want:
            fails.append(f"BBB pre-split px not patched: {mat[tk.index('BBB')]} want px {want}")
        _, tk, mat = ds.read_day(S[10], root)
        if mat[tk.index("BBB"), ds.FIELDS.index("px")] != round(fk.bar("BBB", S[10])["c"] * 1000):
            fails.append("BBB post-split px was altered")
        _, tk, mat = ds.read_day(S[0], root)
        if mat[tk.index("AAA"), ds.FIELDS.index("px")] != round(fk.bar("AAA", S[0])["c"] * 1000):
            fails.append("a non-split name was altered by the patch")
        led = _read_json(root / "splits.json", {})
        if "SPLIT1" not in led.get("applied", {}):
            fails.append("ledger did not record the applied split")
        fk.calls.clear()
        sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN + 1), target=tgt)
        if any(c[0] == "series" for c in fk.calls):
            fails.append("an applied split was re-fetched")
        # (h) a split Polygon has not yet applied in its series stays pending (not-yet), is retried, never patched:
        #     the stored bars were fetched BEFORE the execution date and the series still equals them
        for d in S[:8]:
            hdr, tk, mat = ds.read_day(d, root)
            ds.write_day(d, tk, mat, fetched="2020-01-10T20:00:00", root=root)
        fk.split_list.append({"id": "SPLIT2", "ticker": "AAA", "execution_date": S[8], "split_from": 1, "split_to": 4})
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=6 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        _, tk, mat = ds.read_day(S[0], root)
        if rep["splits"] or "SPLIT2" not in led.get("pending", {}) or mat[tk.index("AAA"), ds.FIELDS.index("px")] != round(fk.bar("AAA", S[0])["c"] * 1000):
            fails.append(f"a not-yet-adjusted split was applied or lost: {rep['splits']} pending={list(led.get('pending', {}))}")
        # (h2) the same split when the stored bars were fetched AFTER the execution date: the store already carries it -> done, nothing patched
        for d in S[:8]:
            hdr, tk, mat = ds.read_day(d, root)
            ds.write_day(d, tk, mat, fetched="2020-01-15T20:00:00", root=root)
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=7 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        _, tk, mat = ds.read_day(S[0], root)
        if rep["splits"] != ["SPLIT2"] or led["applied"].get("SPLIT2", {}).get("verdict") != "already" or mat[tk.index("AAA"), ds.FIELDS.index("px")] != round(fk.bar("AAA", S[0])["c"] * 1000):
            fails.append(f"an already-reflected split was not closed as 'already': {rep['splits']} {led['applied'].get('SPLIT2', {}).get('verdict')}")
        # (h3) fetched ON the split day: the split day's own bar decides — a ~1/r raw jump against the witness = not re-based (not-yet); none = already
        fk.split_list.append({"id": "SPLIT3", "ticker": "DDD.E", "execution_date": S[9], "split_from": 1, "split_to": 5})
        for d in S[:9]:
            hdr, tk, mat = ds.read_day(d, root)
            ds.write_day(d, tk, mat, fetched=S[9] + "T09:00:00", root=root)
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=8 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        if rep["splits"] != ["SPLIT3"] or led["applied"].get("SPLIT3", {}).get("verdict") != "already":
            fails.append(f"on-day fetch without a jump should be 'already': {rep['splits']} {led['applied'].get('SPLIT3', {}).get('verdict')}")
        # now a world where Polygon has NOT re-based: DDD.E trades at 1/5 from S[9] on (raw), history untouched -> the store shows the jump -> not-yet
        fk.post_split = {"DDD.E": {"from": S[9], "factor": 0.2}}
        for d in S[:9]:
            hdr, tk, mat = ds.read_day(d, root)
            ds.write_day(d, tk, mat, fetched=S[9] + "T09:00:00", root=root)
        fk.split_list.append({"id": "SPLIT4", "ticker": "DDD.E", "execution_date": S[9], "split_from": 1, "split_to": 5})
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=9 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        if rep["splits"] or "SPLIT4" not in led.get("pending", {}):
            fails.append(f"on-day fetch WITH a jump should stay pending (not-yet): {rep['splits']} pending={list(led.get('pending', {}))}")
        fk.post_split = {}
        # (h4) a store fetched the day AFTER the split (E+1 <= SPLIT_SETTLE_DAYS) while Polygon had not re-based either source:
        #      the split-day jump says not-yet — the split stays pending; once Polygon re-bases, the next HOURLY try (not the
        #      next page load: a re-judge inside the cooldown must not pull the series) sees the factor and patches the history
        fk.post_split = {"CCC": {"from": S[9], "factor": 0.2}}
        for d in S:                                                   # the whole store as a cold E+1 fetch would have it: raw post-split tail, un-based history
            tk, mat = ds.encode_bars([fk.bar(t, d) for t in fk.tickers])
            ds.write_day(d, tk, mat, fetched=S[10] + "T09:00:00", root=root)
        fk.split_list.append({"id": "SPLIT5", "ticker": "CCC", "execution_date": S[9], "split_from": 1, "split_to": 5})
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=10 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        if "SPLIT5" in rep["splits"] or "SPLIT5" not in led.get("pending", {}):
            fails.append(f"E+1 fetch WITH a jump should stay pending: {rep['splits']} pending={list(led.get('pending', {}))}")
        fk.series_adjust["CCC"] = {"before": S[9], "factor": 0.2}     # Polygon re-bases: the series is now uniformly post-split
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=10 * RESETTLE_COOLDOWN + 60), target=tgt)
        if any(c == ("series", "CCC") for c in fk.calls) or "SPLIT5" in rep["splits"]:
            fails.append("a pending split was re-judged inside the splits cooldown")
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=11 * RESETTLE_COOLDOWN), target=tgt)
        led = _read_json(root / "splits.json", {})
        _, tk, mat = ds.read_day(S[0], root)
        want = round(fk.bar("CCC", S[0], raw=True)["c"] * 0.2 * 1000)
        if rep["splits"] != ["SPLIT5"] or led["applied"].get("SPLIT5", {}).get("verdict") != "applied" or mat[tk.index("CCC"), ds.FIELDS.index("px")] != want:
            fails.append(f"E+1 fetch, Polygon re-based an hour later: {rep['splits']} {led['applied'].get('SPLIT5', {}).get('verdict')} px={mat[tk.index('CCC'), ds.FIELDS.index('px')]} want {want}")
        fk.post_split = {}; fk.series_adjust.pop("CCC")
        # (h5) an abandoned split is a visible store fact
        led = _read_json(root / "splits.json", {})
        led["abandoned"]["SPLITX"] = {"ticker": "ZZZ", "execution_date": S[3], "note": "rigged"}
        _write_json(root / "splits.json", led)
        if store_status(root, tgt)["splits_abandoned"] != ["ZZZ"]:
            fails.append("store_status does not surface an abandoned split")
        # (t) the target flips to 'today' at 16:00 EASTERN in both DST and standard time
        if latest_expected_session(dt.datetime(2026, 1, 14, 20, 30, tzinfo=dt.timezone.utc)) != dt.date(2026, 1, 13):     # 15:30 EST: still yesterday
            fails.append("target flipped before the close in EST")
        if latest_expected_session(dt.datetime(2026, 1, 14, 21, 1, tzinfo=dt.timezone.utc)) != dt.date(2026, 1, 14):      # 16:01 EST: today
            fails.append("target did not flip after the close in EST")
        if latest_expected_session(dt.datetime(2026, 7, 14, 20, 1, tzinfo=dt.timezone.utc)) != dt.date(2026, 7, 14):      # 16:01 EDT: today
            fails.append("target did not flip after the close in EDT")
        # (i) sessions() contract: complete -> the list; a hole -> StoreIncomplete naming it
        if sessions(root) != S:
            fails.append("sessions() != the calendar on a complete store")
        (root / f"{S[4]}.bin").unlink()
        try:
            sessions(root)
            fails.append("sessions() did not refuse an incomplete store")
        except StoreIncomplete as e:
            if e.missing != [S[4]]:
                fails.append(f"StoreIncomplete lists {e.missing}")
        # (j) a busy lock is reported, not queued
        _lock.acquire()
        try:
            if sync(root=root, fetch=fk, now=now, target=tgt) != {"busy": True}:
                fails.append("a concurrent sync did not report busy")
        finally:
            _lock.release()

        # ---- THE FACTS (the reference store under the same contract) — a fresh root, sessions first
        td2 = Path(tempfile.mkdtemp(prefix="orchard-ingest-facts-"))   # its OWN local root: rigs a-j already filled td/cache/ref
        root2 = td2 / "days"
        ref2 = td2 / "cache" / "ref"                                  # sync() derives it from the root: <local>/days <-> <local>/cache/ref
        fk = _Fake(S)
        n0 = dt.datetime(2020, 1, 17, 18, 0, 0)
        # (f0) sessions incomplete -> facts are NOT attempted (the expected set is not final yet)
        fk.unposted = {S[-1]}
        rep = sync(root=root2, fetch=fk, now=n0, target=tgt)
        if [c for c in fk.calls if c[0] == "ref"] or rep["facts"] is not None:
            fails.append("facts were fetched while the sessions were incomplete")
        # (f1) sessions complete -> exactly the store's ticker union is requested (dash form), records land
        fk.unposted = set()
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=CAL_COOLDOWN + 1), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        if asked != ["AAA", "BBB", "CCC", "DDD-E", "SPY"]:
            fails.append(f"facts requested {asked}, not the store's ticker union in dash form")
        fs = facts_status(root2, ref2)
        if not (fs["expected"] == 5 and fs["present"] == 5 and fs["missing"] == 0):
            fails.append(f"facts_status after a complete pass: {fs}")
        if not (rep["facts"] and rep["facts"]["fetched"] == 5 and rep["facts"]["missing"] == 0):
            fails.append(f"facts report after a complete pass: {rep['facts']}")
        rc = json.loads(fact_file(ref2, "CCC").read_text())
        ra = json.loads(fact_file(ref2, "DDD-E").read_text())
        if not (rc["active"] is False and rc["weighted_shares"] is None and rc["name"] == "C Corp (delisted)"):
            fails.append(f"a delisted name's record is not an honest unknown: {rc}")
        if not (ra["weighted_shares"] == 4e6 and ra["type"] == "CS" and ra["cik"] == "0000000004" and ra["fetched"]):
            fails.append(f"DDD-E's record is wrong: {ra}")
        # (f2) two records deleted -> the next pass asks for exactly those two
        fact_file(ref2, "AAA").unlink(); fact_file(ref2, "SPY").unlink()
        fk.calls.clear()
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=2 * CAL_COOLDOWN), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        if asked != ["AAA", "SPY"]:
            fails.append(f"a store missing two records asked for {asked}")
        # (f3) an interrupted pass (the fetcher dies after 1 record) leaves complete files only; the next pass asks for the rest
        for t in ("AAA", "BBB", "CCC"):
            fact_file(ref2, t).unlink()
        fk.calls.clear(); fk.fail_after = 1
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=3 * CAL_COOLDOWN), target=tgt)
        landed = sorted(f.stem for f in ref2.glob("*.json") if not f.name.startswith("_"))   # the folder's index is bookkeeping, not a record
        if len(landed) != 3 or any(f.suffix == ".tmp" for f in ref2.iterdir()):
            fails.append(f"an interrupted facts pass left {landed} + temps {[f.name for f in ref2.glob('*.tmp')]}")
        fk.fail_after = None; fk.calls.clear()
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=4 * CAL_COOLDOWN), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        want = sorted(t for t in ("AAA", "BBB", "CCC") if t not in landed)
        if asked != want or facts_status(root2, ref2)["missing"] != 0:
            fails.append(f"after the interruption the next pass asked for {asked}, expected {want}; status {facts_status(root2, ref2)}")
        # (f4) staleness: an ACTIVE record older than FACTS_REFRESH_DAYS is re-fetched; a delisted one never is
        import factstore as _fsm                                    # the rig's own `fs` is its facts report, not the module
        for t, days in (("AAA", FACTS_REFRESH_DAYS + 10), ("CCC", FACTS_REFRESH_DAYS + 10), ("BBB", 3)):
            _fsm.note_checked(ref2, t, n0 - dt.timedelta(days=days))   # WHEN a name was last checked is the bookkeeping beside the facts (2026-09-08), never the stamp inside the record
        _fsm.flush_checked(ref2)
        fk.calls.clear()
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=5 * CAL_COOLDOWN), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        if asked != ["AAA"] or rep["facts"]["stale"] != 1:
            fails.append(f"staleness pass asked for {asked} (stale {rep['facts']['stale']}), expected AAA only (BBB fresh, CCC delisted)")
        # (f5) the record shape: exactly the one-source fields, nothing else (no mcap, no sic_desc)
        if set(json.loads(fact_file(ref2, "AAA").read_text())) != {"name", "type", "weighted_shares", "class_shares", "cik", "sic", "active", "fetched"}:
            fails.append(f"reference record fields: {sorted(json.loads(fact_file(ref2, 'AAA').read_text()))}")
    finally:
        shutil.rmtree(td, ignore_errors=True)
        try:
            shutil.rmtree(td2, ignore_errors=True)
        except NameError:
            pass
    print("ingest selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--status" in sys.argv:
        print(json.dumps(store_status(), indent=1))
        sys.exit(0)
    t0 = time.time()

    def _p(d, t, phase):
        if t and (d % 25 == 0 or d == t):
            print(f"  {phase} {d}/{t}  {d / max(1e-9, time.time() - t0):.1f}/s", flush=True)
    r = sync(progress=_p)
    print(json.dumps(r, indent=1))
    print(f"{time.time() - t0:.0f}s")
