"""ONE INGEST — the single owner of "the local day store is complete from START through the newest
expected session".

`sync()` is idempotent and resumable and is called the same way at every launch and every five minutes:
it computes the sessions that must exist (the trading calendar), diffs them against the store, fetches
ONLY the missing ones (whole-market grouped daily from Polygon, a few in parallel, one atomic file per
session), re-settles the recent tail (late off-exchange volume lands after the close, so a session's
first capture is a preliminary undercount), and keeps the split FEED current (the store is RAW - bars as
traded, never patched; the build applies every split by security identity, library/identity.py). A cold machine is
~2,160 missing sessions, a hole in the middle is the hole, one session behind is 1, current is 0 — the
SAME code path, no cold-start branch; progress is real counts, and the report says what happened.

THE CALENDAR (2026-10-02): the exchange's own (exchange_time - XNYS: holidays and early closes), from START through the last
session closed. Whether Polygon has POSTED a session is the feed's own answer, asked when the store fetches it: a session at the end
the feed has not posted yet is AWAITING THE FEED - it neither blocks a build nor counts as missing, and is asked again after
UNPOSTED_COOLDOWN; a session the feed has posted but the store lacks, or any hole, is MISSING. (It was SPY's daily bars, kept as
calendar.json - which said "which sessions exist" and "what the feed posted" in one file; the two agreed with XNYS on all 2,199
sessions.) The browser's date axis is the DATASET's calendar = the store's sessions at build time.

Civility: at most PARALLEL grouped calls in flight; the calendar / an unposted session / the splits feed
are not re-asked more often than their cooldowns (a page load calls sync too). Nothing here raises for
a data problem — the report carries errors — but a fetcher that keeps failing aborts the pass early
(the next call retries), and the day files it did write are complete by construction.

`ORCHARD_LOCAL` relocates the store (paths.py); `fetch=` injects a fake fetcher (the selftest below).
"""

import fileio
import datetime as dt
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build/sync under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import daystore as ds
import exchange_time as XT
import factstore as fs
import polygon_fetch as pf
import candles_archive as arc
from paths import ARCHIVE, DAYS, REF, MEMBERS, fact_file, fact_ticker

START = "2018-01-01"
PARALLEL = 8                                    # grouped-daily calls in flight (the paid plan has no cap; be civil)
UNPOSTED_COOLDOWN = 120                         # s: a session the feed has not posted is not re-asked more often (F5-heavy sessions)
RESETTLE_WINDOW = 7                             # sessions of tail to re-pull & overwrite (late volume settles within ~1-2; 7 is safe margin)
RESETTLE_COOLDOWN = 3600                        # s: hourly re-check catches the settle without re-hitting Polygon every page load
SPLITS_COOLDOWN = 3600                          # s: the splits feed is asked hourly
SPLITS_MARGIN_DAYS = 3                          # re-ask a little behind the cursor: Polygon can post a split record late
CANDLE_PARALLEL = 16                           # candle asks in flight (measured 2026-10-08: ~5.6 a second at 16, the plan has no cap)
RECHECK_RECENT = 7                             # the newest sessions asked again every RECHECK_RECENT_S (Polygon revises late prints for a day or two, and later still)
RECHECK_RECENT_S = 3600
RECHECK_DAYS = 30                              # every older month (a session for the whole market) asked again once this many days since its last ask
CANDLE_PASS_BUDGET = 600                       # s: a pass asks for candles at most this long - the daily sync is never held behind a long fill; the next pass derives the rest again
ABORT_AFTER = 5                                 # consecutive fetch failures that end this pass (network down: don't hammer 2,000 calls)
FACTS_REFRESH_DAYS = 30                         # an ACTIVE name's reference record is re-fetched after this long (share counts move on buybacks/offerings; Polygon updates from filings)

_lock = threading.Lock()                        # one sync at a time per process
_unposted = {}                                  # (root, date) -> last attempt: a session Polygon had no bars for yet


# ---------------------------------------------------------------- the fetcher --------------------------------
class Polygon:
    """The real fetcher: four questions asked of Polygon. A fake with the same four methods drives the selftest."""

    def __init__(self, key=None):
        self.key = key or pf.key()

    def _pages(self, url):
        rows = []
        while url:
            d = pf.get(url, self.key)
            rows += d.get("results", []) or []
            url = d.get("next_url")
        return rows

    def grouped(self, date):
        """The whole US market's 1-day candles of one session - the REPLY as sent (polygon_fetch.candles: RAW, as traded - the build
        adjusts, by identity); its results are empty while Polygon has not posted the session."""
        return pf.candles("1day", pf.MARKET, date, date, self.key)

    def candles(self, size, scope, frm, to):
        """One security's candles of a size over a stretch - the REPLY as sent (polygon_fetch.candles)."""
        return pf.candles(size, scope, frm, to, self.key)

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
            r = pf.get(f"https://api.polygon.io/v3/reference/tickers/{poly}", self.key).get("results") or {}
        except urllib.error.HTTPError as e:
            if e.code != 404:                          # 404 = not a live listing (delisted, or a warrant/unit/preferred suffix the detail endpoint doesn't serve): ask the list view
                raise
            r = {}
        if r:
            return r, True
        try:
            rs = pf.get(f"https://api.polygon.io/v3/reference/tickers?ticker={poly}&active=false&limit=1", self.key).get("results") or []
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            rs = []
        return (rs[0] if rs else {}), False            # {} = Polygon knows nothing about this symbol: an honest all-null record, written once (never re-asked)

    def identity(self, ticker, date):
        """WHO THIS TICKER WAS ON A DATE (identity.py, 2026-09-22): Polygon's detail record as of that day - the security's id
        (composite_figi), the company number (cik), the name. {} = the source does not know the ticker on that date."""
        import urllib.error
        try:
            return pf.get(f"https://api.polygon.io/v3/reference/tickers/{ticker.replace('-', '.')}?date={date}", self.key).get("results") or {}
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            return {}


def _ms_day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def latest_expected_session(now_utc=None):
    """The last session whose close has passed (exchange_time's calendar: holidays and early closes by the exchange's own schedule;
    2026-10-02 - it was the last weekday past 16:00, holiday-blind)."""
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    cal = XT.Calendar.xnys()
    k = cal.last_closed(XT.inst(now))
    return dt.date.fromisoformat(cal.dates[k])


# ---------------------------------------------------------------- the store's sidecars ------------------------
def _read_json(p, default):
    try:
        return fileio.read_json(p)
    except (OSError, ValueError):
        return default


def calendar(through=None):
    """The sessions the store holds: the exchange's (exchange_time), from START through `through` (the last session closed by default)."""
    end = str(through or latest_expected_session())
    return [d for d in XT.Calendar.xnys().dates if START <= d <= end]


def store_status(root=None, target=None):
    """What IS (derived, never asserted): the calendar's sessions vs present, the AWAITING ones (at the end, the feed said when last asked), the MISSING ones (every other absent session), the store's through-date."""
    root = Path(root or DAYS)
    sess = calendar(target)
    present = ds.sessions_present(root)
    pset = set(present)
    last = present[-1] if present else None
    absent = [d for d in sess if d not in pset]
    awaiting = [d for d in absent if (last is None or d > last) and (str(root), d) in _unposted]
    missing = [d for d in absent if d not in awaiting]
    stray = sorted(pset - set(sess))                    # day files the calendar does not name: still real sessions
    posted = [d for d in sess if d not in awaiting]
    return {"expected": len(posted), "present": len(present), "missing": missing, "awaiting": awaiting, "stray": len(stray),
            "splits_read": sum(len(v) for v in (_read_json(root / "splits_feed.json", {}).get("rows") or {}).values()),
            "through": present[-1] if present else None,
            "calendar_through": posted[-1] if posted else None,
            "target": str(target or latest_expected_session())}


def sessions(root=None, target=None):
    """The complete, ordered session list a build may rely on (the awaiting ones excluded) - raises StoreIncomplete when it may not."""
    st = store_status(root, target)
    if st["expected"] == 0:
        raise StoreIncomplete("the day store's calendar is empty", [])
    if st["missing"]:
        raise StoreIncomplete(f"the day store is missing {len(st['missing'])} of {st['expected']} sessions ({st['missing'][0]}..{st['missing'][-1]})", st["missing"])
    return [d for d in calendar(target) if d not in st["awaiting"]]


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
    fileio.write_json(root / "tickers.json", idx)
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
            fileio.write_bytes(dst / fn, f.read_bytes())
            meta[fn] = sha
            changed = True
    if changed:
        meta["mirrored"] = dt.datetime.now().isoformat(timespec="seconds")
        fileio.write_json(dst / "meta.json", meta)
    return changed


def fact_universe():
    """The names whose EDGAR facts the ingest OWNS (earnings dates, quarterly filings): the survivorship-free S&P
    universe (every point-in-time member) + the watchlist names — what the cross-sectional views read
    (the S&P treemap's P/E, the EPS bars of every chartable saved name). EDGAR payloads are heavy (a large filer's
    companyfacts runs to megabytes), so the whole 24k-name market is NOT swept: a name outside this set is fetched on
    view (edgar_fin.ensure_quarters through viz/fundq) — the same writer, a different trigger."""
    import sp500_universe as spu
    names = set(spu.universe())
    import watchlist as _wl
    names |= set(_wl.names())                                    # THE WATCHLIST'S ONE READER (2026-10-03): this sweep read library/watchlist.txt, a file that is not there - the list lives in library/data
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
                r = fileio.read_json(fact_file(ref, t))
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
        arch = ARCHIVE if root == Path(DAYS) else root.parent / "candles_archive"
        if ref is None:                                             # the reference store lives beside the day store: <local>/days <-> <local>/cache/ref (a rig's temp root gets its own)
            ref = REF if root == Path(DAYS) else root.parent / "cache" / "ref"
        return _sync(progress, root, fetch, now or dt.datetime.now(), target or latest_expected_session(), Path(ref), Path(arch))
    finally:
        _lock.release()


def _sync(progress, root, fetch, now, target, ref_root, arch):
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

    expected = calendar(target)                                       # 1. THE CALENDAR: the exchange's sessions through the target (exchange_time)

    # 2. THE DIFF, then fetch exactly the missing sessions (a few in flight), each an atomic file.
    present = set(ds.sessions_present(root))
    todo = [d for d in expected if d not in present and _due(_unposted.get((str(root), d)), now, UNPOSTED_COOLDOWN)]
    total = len(todo)
    done = 0
    if progress is not None:
        progress(0, total, "sessions")
    fresh = set()
    if todo:
        consecutive = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_fetch_day, fetch, d, root, now, arch): d for d in todo}
            for f in as_completed(futs):
                d = futs[f]
                try:
                    if f.result():
                        rep["fetched"] += 1
                        rep["changed"] = True
                        fresh.add(d)
                    else:
                        rep["unposted"].append(d)                # the feed has not posted it yet: awaiting the feed (at the end) or missing (a hole); asked again after the cooldown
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

    # 2b. THE ARCHIVE'S HISTORY (2026-10-08): every session the store holds whose reply the candle archive does not hold settled is
    #     asked again and kept as sent - on the first pass the whole history (~2,200 sessions), after that the newest session once its
    #     data has ended; the day file is rewritten only when a cell changed (the dataset does not rebuild for an identical session).
    if not rep["aborted"]:
        cal = XT.Calendar.xnys()
        now_min = XT.inst(XT.now())
        held = arc.held("1day", pf.MARKET, arch, cal)
        back = [d for d in sorted(set(ds.sessions_present(root)) - fresh) if d not in held and arc.settled_at(d, cal) <= now_min]
        if back:
            done, consecutive = 0, 0
            if progress is not None:
                progress(0, len(back), "whole-market days archived")
            with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
                futs = {ex.submit(_resettle_day, fetch, d, root, now, arch): d for d in back}
                for f in as_completed(futs):
                    try:
                        if f.result():
                            rep["changed"] = True                         # a session Polygon has revised since the store took it
                        consecutive = 0
                    except Exception as e:
                        rep["errors"].append(f"archive {futs[f]}: {str(e)[:120]}")
                        consecutive += 1
                        if consecutive >= ABORT_AFTER and not rep["aborted"]:
                            rep["aborted"] = True
                            for g in futs:
                                g.cancel()
                    done += 1
                    if progress is not None:
                        progress(done, len(back), "whole-market days archived")

    # 3. RE-SETTLE the recent tail (hourly): late off-exchange prints revise a session's volume upward for
    #    ~1-2 days after its close; the file is overwritten only when a cell actually changed.
    settle = _read_json(root / "settle.json", {})
    present = set(ds.sessions_present(root))
    recent = [d for d in expected[-RESETTLE_WINDOW:] if d in present and d not in fresh]
    if recent and not rep["aborted"] and _due(settle.get("last"), now, RESETTLE_COOLDOWN):
        errs = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_resettle_day, fetch, d, root, now, arch): d for d in recent}
            for f in as_completed(futs):
                try:
                    if f.result():
                        rep["resettled"] += 1
                        rep["changed"] = True
                except Exception as e:
                    errs += 1
                    rep["errors"].append(f"resettle {futs[f]}: {str(e)[:120]}")
        if not errs:
            fileio.write_json(root / "settle.json", {"last": now.isoformat(timespec="seconds"), "window": RESETTLE_WINDOW})

    #     more than RECHECK_DAYS ago is asked again (candle_work's OLD kind, one ask a session); an answer that says the same is kept as a
    #     confirmation, a changed one rewrites its day file. The newest sessions are the hourly re-settle's (step 3).
    if not rep["aborted"]:
        have = set(ds.sessions_present(root))
        due = [w[1] for w in candle_work("1day", [(pf.MARKET, START, max(have))], arch, kinds=("old",)) if w[1] in have] if have else []
        if due:
            with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
                for f in as_completed([ex.submit(_resettle_day, fetch, d, root, now, arch) for d in due]):
                    try:
                        if f.result():
                            rep["changed"] = True
                    except Exception as e:
                        rep["errors"].append(f"asked again: {str(e)[:120]}")
            rep["rechecked"] = len(due)

    # 4. THE SPLIT FEED: every split the market executed since START, a plain fact the build applies by identity (the store is raw).
    if not rep["aborted"]:
        try:
            rep["splits"] = _sync_split_feed(fetch, root, now)
            if rep["splits"]:
                rep["changed"] = True                                 # a new split re-bases a record: the dataset rebuilds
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


def _fetch_day(fetch, date, root, now, arch):
    """One session: grouped -> the reply kept in the candle archive as sent -> encode -> atomic file. False when Polygon has no bars for
    it yet (an empty reply for a whole market is a session not posted, never a session without trades: it is not kept)."""
    reply = fetch.grouped(date)
    bars = pf.results(reply)
    if not bars:
        return False
    arc.add(reply, arch)
    tk, mat = ds.encode_bars(bars)
    ds.write_day(date, tk, mat, fetched=now.isoformat(timespec="seconds"), root=root)
    return True


def _resettle_day(fetch, date, root, now, arch):
    """Re-pull one session: the reply kept in the candle archive (a frame only when Polygon's answer changed); the file overwritten only
    if a cell changed. Returns whether it was."""
    reply = fetch.grouped(date)
    bars = pf.results(reply)
    if not bars:
        return False
    arc.add(reply, arch)
    tk, mat = ds.encode_bars(bars)
    try:
        _, tk0, mat0 = ds.read_day(date, root)
        if tk0 == tk and np.array_equal(mat0, mat):
            return False
    except (OSError, ValueError):
        pass
    ds.write_day(date, tk, mat, fetched=now.isoformat(timespec="seconds"), root=root)
    return True


# ---------------------------------------------------------------- the candles that must exist --------------------
SIZE_WORDS = {"1minute": "1-minute", "1day": "1-day"}


def candle_work(size, stretches, arch=None, now_min=None, cal=None, now_s=None, kinds=("missing", "recent", "old")):
    """WHAT MUST BE ASKED (2026-10-08, the contract the sessions have: expected - present = the work; and candles are checked
    periodically and updated): for each (scope, first, last) stretch - a security as Polygon names it (or the whole market) and the dates
    it carried that name - over its sessions from max(first, START) to last whose data has ended (candles_archive.settled_at):
      1. MISSING - the sessions no reply holds settled, newest months first;
      2. RECENT - the newest RECHECK_RECENT sessions of the calendar, last asked more than RECHECK_RECENT_S ago, asked again as one;
      3. OLD - a month whose sessions were last asked more than RECHECK_DAYS days ago, asked again, the longest unasked first.
    One ask per scope and month (the whole market: per session, its endpoint's unit). An answer that says nothing new is kept as a
    confirmation (candles_archive.add), so the next pass knows it was asked. `kinds` picks among the three."""
    import bisect
    cal = cal or XT.Calendar.xnys()
    now_min = XT.inst(XT.now()) if now_min is None else now_min
    now_s = time.time() if now_s is None else now_s
    arch = Path(arch) if arch is not None else ARCHIVE
    k_last = bisect.bisect_right([arc.settled_at(d, cal) for d in cal.dates[-400:]], now_min) - 1 + len(cal.dates) - 400
    recent_from = cal.dates[max(0, k_last - RECHECK_RECENT + 1)] if k_last >= 0 else None
    missing, recent, old = [], [], []
    for scope, a, b in stretches:
        days = [d for d in cal.dates[bisect.bisect_left(cal.dates, max(a, START)):bisect.bisect_right(cal.dates, b)] if arc.settled_at(d, cal) <= now_min]
        if not days:
            continue
        held = arc.held(size, scope, arch, cal)
        last = arc.asked(size, scope, arch, cal)
        unit = (lambda d: d) if scope == pf.MARKET else (lambda d: d[:7])
        miss, rec, by = {}, [], {}
        for d in days:
            if d not in held:
                miss.setdefault(unit(d), []).append(d)
            elif recent_from is not None and d >= recent_from and now_s - last.get(d, 0) > RECHECK_RECENT_S:
                rec.append(d)
            else:
                by.setdefault(unit(d), []).append(d)
        missing += [(scope, v[0], v[-1]) for v in miss.values()]
        if rec:
            recent += [(scope, d, d) for d in rec] if scope == pf.MARKET else [(scope, rec[0], rec[-1])]
        for u, v in by.items():
            seen = min(last.get(d, 0) for d in v)
            if u not in miss and now_s - seen > RECHECK_DAYS * 86400:
                old.append((seen, (scope, v[0], v[-1])))
    missing.sort(key=lambda w: (w[1][:7], w[0]), reverse=True)
    old.sort(key=lambda x: x[0])
    return (missing if "missing" in kinds else []) + (recent if "recent" in kinds else []) + ([w for _seen, w in old] if "old" in kinds else [])


def sync_candles(size, stretches, progress=None, arch=None, fetch=None, budget=CANDLE_PASS_BUDGET, now_min=None, now_s=None, kinds=("missing", "recent", "old")):
    """THE CANDLES THAT MUST EXIST, ASKED (2026-10-08): candle_work's asks, CANDLE_PARALLEL at a time, each reply kept in the candle
    archive as sent; asks stop being started once `budget` seconds have passed (the rest is derived again next pass). Consecutive
    failures end the pass (the network is down). progress(done, total, phase). Returns the report."""
    fetch = fetch or Polygon()
    arch = Path(arch) if arch is not None else ARCHIVE
    work = candle_work(size, stretches, arch, now_min, now_s=now_s, kinds=kinds)
    rep = {"size": size, "work": len(work), "asked": 0, "kept": 0, "errors": [], "aborted": False, "budget_spent": False}
    phase = "months of %s candles" % SIZE_WORDS.get(size, size)
    if progress is not None and work:
        progress(0, len(work), phase)
    t0 = time.time()
    consecutive = 0
    with ThreadPoolExecutor(max_workers=CANDLE_PARALLEL) as ex:
        it = iter(work)
        live = {}

        def start():
            for w in it:
                live[ex.submit(lambda w=w: arc.add(fetch.candles(size, *w), arch))] = w
                return True
            return False
        for _ in range(CANDLE_PARALLEL):
            if not start():
                break
        while live:
            f = next(as_completed(list(live)))
            w = live.pop(f)
            rep["asked"] += 1
            try:
                if f.result():
                    rep["kept"] += 1
                consecutive = 0
            except Exception as e:
                rep["errors"].append(f"{w[0]} {w[1]}..{w[2]}: {str(e)[:120]}")
                consecutive += 1
                if consecutive >= ABORT_AFTER:
                    rep["aborted"] = True
            if progress is not None:
                progress(rep["asked"], len(work), phase)
            if rep["aborted"]:
                continue                                                    # let the asks in flight finish, start no more
            if time.time() - t0 > budget:
                rep["budget_spent"] = True
                continue
            start()
    rep["left"] = len(work) - rep["asked"]
    return rep


# ---------------------------------------------------------------- the split feed ---------------------------------
def _sync_split_feed(fetch, root, now):
    """THE SPLIT FEED as a fact (2026-09-22): every split the market executed since START, from Polygon's bulk feed - read whole
    the first time (~11,000 records, seconds), then extended from a cursor a little behind the last read (a record can be posted
    late) once an hour. splits_feed.json: {"cursor", "checked", "rows": {ticker: [[execution_date, from, to], ...]}}, deduped
    by the record's id. Returns the ids new to this pass. The store is RAW; the build applies these, by security identity."""
    f = root / "splits_feed.json"
    led = _read_json(f, {}); ck = _read_json(root / "splits_checked.json", {})
    checked = max(led.get("checked") or "", ck.get("checked") or "") or None
    cursor = max(led.get("cursor") or "", ck.get("cursor") or "") or None
    if not _due(checked, now, SPLITS_COOLDOWN):
        return []
    since = (dt.date.fromisoformat(cursor) - dt.timedelta(days=SPLITS_MARGIN_DAYS)).isoformat() if cursor else START
    rows = led.get("rows") or {}
    have = {sid for lst in rows.values() for x in lst for sid in [x[3]] if len(x) > 3}
    new = []
    for r in fetch.splits(since):
        sid = str(r.get("id") or f"{r['ticker']}|{r['execution_date']}|{r['split_from']}|{r['split_to']}")
        if sid in have or not (r.get("ticker") and r.get("execution_date") and r.get("split_from") and r.get("split_to")):
            continue
        rows.setdefault(r["ticker"].replace(".", "-"), []).append([r["execution_date"], float(r["split_from"]), float(r["split_to"]), sid])
        have.add(sid); new.append(sid)
    for lst in rows.values():
        lst.sort()
    if new or not led.get("rows"):                                # THE FACT FILE MOVES ONLY WHEN THE FACT CHANGES: its mtime rebuilds the dataset (refresh.dataset_stale); the hourly check is bookkeeping beside it
        fileio.write_json(f, {"cursor": now.date().isoformat(), "checked": now.isoformat(timespec="seconds"), "rows": rows})
    else:
        fileio.write_json(root / "splits_checked.json", {"checked": now.isoformat(timespec="seconds"), "cursor": now.date().isoformat()})
    return new


def split_feed(root=None):
    """{ticker (dash form): [(execution_date, price factor)]} from the store's feed - factor = from / to (a 1-for-20 reverse
    split = 20: the prices before it are multiplied by 20; a 4-for-1 = 0.25). Empty until the feed was read."""
    led = _read_json(Path(root or DAYS) / "splits_feed.json", {})
    return {t: [(x[0], float(x[1]) / float(x[2])) for x in lst if float(x[2])] for t, lst in (led.get("rows") or {}).items()}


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
        self.post_split = {}                                          # ticker -> {"from", "factor"}: the bars from the split day on trade at the new scale (RAW, as a real split looks in the store)
        self.n_grouped = 0
        self.asked_at = None                                          # candle asks: when the fake says it was asked (None = now)
        self.bump_candles = 0.0                                       # candle asks: a revision - every price this much higher

    def bar(self, t, d, raw=False):
        """The world's bar for (t, d), AS TRADED (the store is raw); `raw` = before any rigged split."""
        i = self.sessions.index(d) + 1
        j = self.tickers.index(t) + 1
        base = float(j * 10 + i)                                      # e.g. AAA d1 = 11.0
        b = {"T": t, "o": base, "h": base + 0.5, "l": base - 0.5, "c": base + 0.25, "v": float(1000 * j * i + self.bump.get(d, 0) * (t == "AAA")),
             "vw": None if t == "CCC" else base + 0.1, "n": j * i}
        ps = self.post_split.get(t)                                   # a split: the bars from its day on are at the new scale, the history stays as it traded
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
        bars = [] if date in self.unposted else [self.bar(t, date) for t in self.tickers]
        t = time.time()
        return {"size": "1day", "scope": pf.MARKET, "url": "fake/grouped/%s" % date, "asked": {"from": date, "to": date}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"status": "OK", "resultsCount": len(bars), "results": bars}).encode()]}

    def candles(self, size, scope, frm, to):
        """A security's 1-minute candles: two a session (the open and the last minute), the security's index in the price."""
        self.calls.append(("candles", size, scope, frm, to))
        if self.fail_after is not None and len([c for c in self.calls if c[0] == "candles"]) > self.fail_after:
            raise RuntimeError("network down (rigged)")
        cal = XT.Calendar.xnys()
        import bisect
        bars = []
        for d in cal.dates[bisect.bisect_left(cal.dates, frm):bisect.bisect_right(cal.dates, to)]:
            for m, px in ((cal.open(d), 10.0 + self.bump_candles), (cal.close(d) - 1, 10.5 + self.bump_candles)):
                bars.append({"t": m * 60000, "o": px, "h": px, "l": px, "c": px, "v": 100.25, "vw": px, "n": 3})
        t = time.time() if self.asked_at is None else self.asked_at
        return {"size": size, "scope": scope, "url": "fake/%s/%s/%s/%s" % (size, scope, frm, to), "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"status": "OK", "results": bars}).encode()]}

    def splits(self, since):
        self.calls.append(("splits", since))
        return [s for s in self.split_list if s["execution_date"] >= since]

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
    S = [f"2020-01-{d:02d}" for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17)]     # the exchange's sessions of 2-17 January 2020
    start_was = globals()["START"]; globals()["START"] = S[0]           # the calendar's window: the rig world's first session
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
        arch = td / "candles_archive"                                 # THE CANDLE ARCHIVE beside the rig's store (2026-10-08)
        held_a = arc.held("1day", pf.MARKET, arch)
        fr_a = arc.frames("1day", pf.MARKET, arch)
        if sorted(held_a) != S or len(fr_a) != 12 or any(arc.read("1day", pf.MARKET, d, d, arch) != [fk.bar(t, d) for t in fk.tickers] for d in S):
            fails.append(f"the cold sync did not keep every session's reply as sent: held {sorted(held_a)}, {len(fr_a)} frames")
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
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != [d for d in S if d not in have] or rep["missing"] != 0:
            fails.append(f"resume requested {got} instead of the {12 - len(have)} remaining")
        # build may proceed through the session before), re-asked only after the cooldown; a session NOT at the end the feed has not posted is missing
        shutil.rmtree(root)
        fk = _Fake(S); fk.unposted = {S[-1]}
        rep = sync(root=root, fetch=fk, now=now, target=tgt)
        st_d = store_status(root, tgt)
        if rep["unposted"] != [S[-1]] or rep["missing"] != 0 or st_d["awaiting"] != [S[-1]] or (root / f"{S[-1]}.bin").exists() or rep["through"] != S[-2] or sessions(root, tgt) != S[:-1]:
            fails.append(f"an unposted last session is not awaiting the feed: {rep} {st_d}")
        fk.calls.clear()
        sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=10), target=tgt)
        if any(c == ("grouped", S[-1]) for c in fk.calls):
            fails.append("an unposted session was re-asked inside its cooldown")
        fk.unposted = set(); fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
        if rep["fetched"] != 1 or rep["missing"] != 0:
            fails.append(f"unposted session did not land after the cooldown: {rep}")
        # (e) settle: a bumped volume in the tail is re-pulled and overwritten atomically; the file's ints change exactly there
        fk.bump = {S[-3]: 5000}; fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=RESETTLE_COOLDOWN + UNPOSTED_COOLDOWN + 2), target=tgt)
        _, tk, mat = ds.read_day(S[-3], root)
        v = mat[tk.index("AAA"), ds.FIELDS.index("vol")]
        if rep["resettled"] != 1 or v != round((1000 * 1 * (S.index(S[-3]) + 1) + 5000) * 1e6) or not rep["changed"]:   # millionths of a share
            fails.append(f"settle: resettled={rep['resettled']} AAA vol int={v}")
        fr_e = [f for f in arc.frames("1day", pf.MARKET, arch) if not f[0].get("same")]          # the frames with candles (re-asks that said the same are confirmations)
        if len(fr_e) != 13 or fr_e[-1][0]["asked"] != {"from": S[-3], "to": S[-3]} or arc.read("1day", pf.MARKET, S[-3], S[-3], arch)[0]["v"] != fk.bar("AAA", S[-3])["v"]:
            fails.append(f"a revised session is one newer frame in the archive, read in place of the old: {len(fr_e)} frames")
        # (f) day-file round trip on this market incl. NULL vw for CCC
        _, tk, mat = ds.read_day(S[0], root)
        tk2, mat2 = ds.encode_bars([fk.bar(t, S[0]) for t in fk.tickers])
        if tk != tk2 or not np.array_equal(mat, mat2) or mat[tk.index("CCC"), ds.FIELDS.index("vw")] != ds.NULL:
            fails.append("stored day != direct encode of the same bars")
        # (g) THE SPLIT FEED IS A FACT, THE STORE STAYS RAW (2026-09-22): a 2-for-1 on BBB executed on S[10] - the feed records it, no stored
        #     bar is touched, a second pass inside the cooldown does not re-read the feed, one after it reads only from the cursor
        fk.split_list = [{"id": "SPLIT1", "ticker": "BBB", "execution_date": S[10], "split_from": 1, "split_to": 2}]
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN), target=tgt)
        if rep["splits"] != ["SPLIT1"] or split_feed(root) != {"BBB": [(S[10], 0.5)]}:
            fails.append(f"the split feed was not recorded: {rep['splits']} {split_feed(root)}")
        _, tk, mat = ds.read_day(S[0], root)
        if mat[tk.index("BBB"), ds.FIELDS.index("px")] != round(fk.bar("BBB", S[0])["c"] * ds.SCALES["px"]):
            fails.append("a raw stored bar was altered by a split")
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN + 60), target=tgt)
        if any(c[0] == "splits" for c in fk.calls) or rep["splits"]:
            fails.append("the split feed was re-read inside its cooldown")
        fk.split_list.append({"id": "SPLIT2", "ticker": "AAA", "execution_date": S[11], "split_from": 3, "split_to": 1})
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN + 2 * SPLITS_COOLDOWN), target=tgt)
        asked = [c for c in fk.calls if c[0] == "splits"]
        if rep["splits"] != ["SPLIT2"] or len(asked) != 1 or asked[0][1] >= S[10] or split_feed(root)["AAA"] != [(S[11], 3.0)] or not rep["changed"]:
            fails.append(f"the feed's second read: {rep['splits']} asked={asked} feed={split_feed(root)}")
        # (h) a session file of another format is not present - the sync fetches that session and overwrites it
        pth = root / f"{S[3]}.bin"; buf = bytearray(pth.read_bytes()); buf[:8] = b"ORCHDAY2"; pth.write_bytes(bytes(buf))
        st = store_status(root, tgt)
        if S[3] not in st["missing"]:
            fails.append(f"a file of another format counted as present: missing={st['missing']}")
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=5 * RESETTLE_COOLDOWN), target=tgt)
        if rep["fetched"] != 1 or ("grouped", S[3]) not in fk.calls or S[3] not in ds.sessions_present(root):
            fails.append(f"the session in another format was not fetched again: fetched={rep['fetched']}")
        # (t) the target flips to 'today' at 16:00 EASTERN in both DST and standard time
        if latest_expected_session(dt.datetime(2026, 1, 14, 20, 30, tzinfo=dt.timezone.utc)) != dt.date(2026, 1, 13):     # 15:30 EST: still yesterday
            fails.append("target flipped before the close in EST")
        if latest_expected_session(dt.datetime(2026, 1, 14, 21, 1, tzinfo=dt.timezone.utc)) != dt.date(2026, 1, 14):      # 16:01 EST: today
            fails.append("target did not flip after the close in EST")
        if latest_expected_session(dt.datetime(2026, 7, 14, 20, 1, tzinfo=dt.timezone.utc)) != dt.date(2026, 7, 14):      # 16:01 EDT: today
            fails.append("target did not flip after the close in EDT")
        if latest_expected_session(dt.datetime(2026, 1, 19, 22, 0, tzinfo=dt.timezone.utc)) != dt.date(2026, 1, 16):      # MLK day 17:00: the Friday before
            fails.append("a holiday was expected as a session")
        if latest_expected_session(dt.datetime(2025, 11, 28, 18, 1, tzinfo=dt.timezone.utc)) != dt.date(2025, 11, 28):    # 13:01 on an early close: today
            fails.append("an early close was not taken at 13:00")
        # (i) sessions() contract: complete -> the list; a hole -> StoreIncomplete naming it
        if sessions(root, tgt) != S:
            fails.append("sessions() != the calendar on a complete store")
        (root / f"{S[4]}.bin").unlink()
        try:
            sessions(root, tgt)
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

        # (k) THE ARCHIVE'S HISTORY: a store complete but an archive empty -> exactly the store's sessions are asked, every reply kept, no day
        #     file rewritten (the cells are the same) and the dataset not marked changed
        sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=5 * RESETTLE_COOLDOWN + 1), target=tgt)   # the store complete again ((i) took S[4] away)
        shutil.rmtree(arch)
        mt0 = {d: (root / f"{d}.bin").stat().st_mtime_ns for d in ds.sessions_present(root)}
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=6 * RESETTLE_COOLDOWN), target=tgt)
        asked_k = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if sorted(arc.held("1day", pf.MARKET, arch)) != sorted(mt0) or any((root / f"{d}.bin").stat().st_mtime_ns != mt0[d] for d in mt0) or rep["changed"] or sorted(set(asked_k)) != sorted(mt0):
            fails.append(f"the archive's history: asked {asked_k}, held {sorted(arc.held('1day', pf.MARKET, arch))}, changed={rep['changed']}")
        # (l) THE CANDLES THAT MUST EXIST: each stretch's settled sessions no reply holds, one ask per scope and month; a second pass asks
        #     nothing; a reply asked inside a session's hours does not hold it - it is asked again once its data has ended; a pass stops
        #     starting asks once its budget is spent and the rest is still the work
        S2 = [f"2020-02-{d:02d}" for d in (3, 4, 5, 6, 7)]
        stretches = [("AAA", S[0], S2[-1]), ("BBB.C", S[3], S[5])]
        fk = _Fake(S)
        arch2 = td / "candles_archive_l"
        rep = sync_candles("1minute", stretches, arch=arch2, fetch=fk)
        asked = sorted(c[2:] for c in fk.calls if c[0] == "candles")
        jan = [d for d in XT.Calendar.xnys().dates if d.startswith("2020-01")]
        if asked != [("AAA", jan[0], jan[-1]), ("AAA", S2[0], S2[-1]), ("BBB.C", S[3], S[5])] or rep["kept"] != 3 or rep["left"] != 0:
            fails.append(f"candle asks: {asked} kept={rep['kept']}")
        if [c["t"] for c in arc.read("1minute", "BBB.C", S[3], S[5], arch2)] != sorted(m * 60000 for d in S[3:6] for m in (XT.Calendar.xnys().open(d), XT.Calendar.xnys().close(d) - 1)):
            fails.append("the kept 1-minute candles are not the ones sent")
        fk.calls.clear()
        rep = sync_candles("1minute", stretches, arch=arch2, fetch=fk)
        if [c for c in fk.calls if c[0] == "candles"] or rep["work"] != 0:
            fails.append("a second pass asked for candles the archive holds")
        cal_l = XT.Calendar.xnys()
        mid = (cal_l.open(S2[-1]) + 60) * 60                             # asked an hour into the last session
        fk.asked_at = mid
        sync_candles("1minute", [("CCC", S2[0], S2[-1])], arch=arch2, fetch=fk, now_min=int(mid // 60) + 10)
        fk.asked_at = None
        fk.calls.clear()
        rep = sync_candles("1minute", [("CCC", S2[0], S2[-1])], arch=arch2, fetch=fk)
        if [c[2:] for c in fk.calls if c[0] == "candles"] != [("CCC", S2[-1], S2[-1])]:
            fails.append(f"a session asked inside its hours was not asked again once its data ended: {[c[2:] for c in fk.calls if c[0] == 'candles']}")
        #     unchanged answers kept as confirmations (no candles stored twice) and nothing asked the next pass; the newest sessions of the
        #     calendar are asked again as one ask once an hour has passed, a changed answer kept as a frame
        t_now = time.time()
        fk.calls.clear()
        fk.asked_at = t_now + 31 * 86400
        rep = sync_candles("1minute", stretches, arch=arch2, fetch=fk, now_s=t_now + 31 * 86400)
        asked_m = sorted(c[2:] for c in fk.calls if c[0] == "candles")
        nbody = len([f for f in arc.frames("1minute", "AAA", arch2) if not f[0].get("same")])
        fk.calls.clear()
        rep2 = sync_candles("1minute", stretches, arch=arch2, fetch=fk, now_s=t_now + 31 * 86400 + 60)
        if asked_m != [("AAA", jan[0], jan[-1]), ("AAA", S2[0], S2[-1]), ("BBB.C", S[3], S[5])] or rep["kept"] != 0 or nbody != 2 or [c for c in fk.calls if c[0] == "candles"]:
            fails.append(f"31 days on: asked {asked_m}, new frames {rep['kept']}, AAA frames with candles {nbody}")
        calx = XT.Calendar.xnys()
        kl = max(k for k, d in enumerate(calx.dates) if arc.settled_at(d, calx) <= XT.inst(XT.now()))
        rs = [("RCN", calx.dates[kl - 20], calx.dates[kl])]
        fk.asked_at = None
        sync_candles("1minute", rs, arch=arch2, fetch=fk)                    # the stretch filled
        fk.calls.clear()
        fk.asked_at = t_now + 2 * 3600
        rep = sync_candles("1minute", rs, arch=arch2, fetch=fk, now_s=t_now + 2 * 3600)
        asked_r = [c[2:] for c in fk.calls if c[0] == "candles"]
        fk.calls.clear()
        sync_candles("1minute", rs, arch=arch2, fetch=fk, now_s=t_now + 2 * 3600 + 60)
        again_r = [c for c in fk.calls if c[0] == "candles"]
        if asked_r != [("RCN", calx.dates[kl - RECHECK_RECENT + 1], calx.dates[kl])] or rep["kept"] != 0 or again_r:
            fails.append(f"the newest sessions an hour on: asked {asked_r}, new frames {rep['kept']}, asked again {again_r}")
        fk.bump_candles = 1.0                                                 # Polygon revises: the same sessions answer differently
        fk.asked_at = t_now + 4 * 3600
        rep = sync_candles("1minute", rs, arch=arch2, fetch=fk, now_s=t_now + 4 * 3600)
        if rep["kept"] != 1 or arc.read("1minute", "RCN", calx.dates[kl], calx.dates[kl], arch2)[0]["c"] != 11.0:
            fails.append(f"a revised answer was not kept as a frame and read: kept {rep['kept']}")
        fk.bump_candles = 0.0
        fk.asked_at = None
        mk_old = candle_work("1day", [(pf.MARKET, S[0], S[-1])], arch, now_s=t_now + 31 * 86400, kinds=("old",))
        if mk_old != [(pf.MARKET, d, d) for d in S] or candle_work("1day", [(pf.MARKET, S[0], S[-1])], arch, kinds=("old",)):
            fails.append(f"the whole market's older sessions 31 days on: {mk_old[:3]}")
        many = [("M%02d" % k, S[0], S[-1]) for k in range(40)]
        rep = sync_candles("1minute", many, arch=arch2, fetch=fk, budget=0)
        if rep["asked"] != CANDLE_PARALLEL or rep["left"] != 40 - CANDLE_PARALLEL or not rep["budget_spent"] or len(candle_work("1minute", many, arch2)) != 40 - CANDLE_PARALLEL:
            fails.append(f"a spent budget: asked {rep['asked']}, left {rep['left']}")

        # ---- THE FACTS (the reference store under the same contract) — a fresh root, sessions first
        td2 = Path(tempfile.mkdtemp(prefix="orchard-ingest-facts-"))   # its OWN local root: rigs a-j already filled td/cache/ref
        root2 = td2 / "days"
        ref2 = td2 / "cache" / "ref"                                  # sync() derives it from the root: <local>/days <-> <local>/cache/ref
        fk = _Fake(S)
        n0 = dt.datetime(2020, 1, 17, 18, 0, 0)
        # (f0) sessions incomplete (a hole the feed has not posted, not at the end: missing) -> facts are NOT attempted
        fk.unposted = {S[5]}
        rep = sync(root=root2, fetch=fk, now=n0, target=tgt)
        if [c for c in fk.calls if c[0] == "ref"] or rep["facts"] is not None:
            fails.append("facts were fetched while the sessions were incomplete")
        # (f1) sessions complete -> exactly the store's ticker union is requested (dash form), records land
        fk.unposted = set()
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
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
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=2 * UNPOSTED_COOLDOWN), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        if asked != ["AAA", "SPY"]:
            fails.append(f"a store missing two records asked for {asked}")
        # (f3) an interrupted pass (the fetcher dies after 1 record) leaves complete files only; the next pass asks for the rest
        for t in ("AAA", "BBB", "CCC"):
            fact_file(ref2, t).unlink()
        fk.calls.clear(); fk.fail_after = 1
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=3 * UNPOSTED_COOLDOWN), target=tgt)
        landed = sorted(f.stem for f in ref2.glob("*.json") if not f.name.startswith("_"))   # the folder's index is bookkeeping, not a record
        if len(landed) != 3 or any(f.suffix == ".tmp" for f in ref2.iterdir()):
            fails.append(f"an interrupted facts pass left {landed} + temps {[f.name for f in ref2.glob('*.tmp')]}")
        fk.fail_after = None; fk.calls.clear()
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=4 * UNPOSTED_COOLDOWN), target=tgt)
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
        rep = sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=5 * UNPOSTED_COOLDOWN), target=tgt)
        asked = sorted(c[1] for c in fk.calls if c[0] == "ref")
        if asked != ["AAA"] or rep["facts"]["stale"] != 1:
            fails.append(f"staleness pass asked for {asked} (stale {rep['facts']['stale']}), expected AAA only (BBB fresh, CCC delisted)")
        # (f5) the record shape: exactly the one-source fields, nothing else (no mcap, no sic_desc)
        if set(json.loads(fact_file(ref2, "AAA").read_text())) != {"name", "type", "weighted_shares", "class_shares", "cik", "sic", "active", "fetched"}:
            fails.append(f"reference record fields: {sorted(json.loads(fact_file(ref2, 'AAA').read_text()))}")
    finally:
        shutil.rmtree(td, ignore_errors=True)
        globals()["START"] = start_was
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
