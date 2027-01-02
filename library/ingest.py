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
UNPOSTED_COOLDOWN; a session the feed has posted but the store lacks, or any hole, is MISSING. THE STATES OF A SESSION THE ARCHIVE DOES
NOT HOLD are derived from that state (2026-12-15), each from the calendar, the instance's now, the archive and the feed's answer on
record (FEED_ANSWERS) - never from what one process remembers: a session closed and not yet settled (candles_archive.settled_at, the one
definition) is NOT SETTLED - not expected, nothing asks it; after the last session held, a settled one with no answer on record is NOT
ASKED YET (due since its settling), one the feed answered "not posted" at T is AWAITING THE FEED - neither blocks a build, which goes
through the last session held, and a tail of several is the same; a session lacking with a held session after it is MISSING and blocks
every build. (It was SPY's daily bars, kept as calendar.json - which said "which sessions exist" and "what the feed posted" in one file;
the two agreed with XNYS on all 2,199 sessions.) The browser's
date axis is the DATASET's calendar = the store's sessions at build time.

Civility: at most PARALLEL grouped calls in flight; the calendar / an unposted session / the splits feed
are not re-asked more often than their cooldowns (a page load calls sync too). Nothing here raises for
a data problem — the report carries errors — but a fetcher that keeps failing aborts the pass early
(the next call retries), and the day files it did write are complete by construction.

`ORCHARD_LOCAL` relocates the store (paths.py); `fetch=` injects a fake fetcher (the selftest below).
"""

import fileio
import contextlib
import datetime as dt
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build/sync under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import exchange_time as XT
import factstore as fs
import reference
import polygon_fetch as pf
import candles_archive as arc
import candle_store as cstore
from paths import ARCHIVE, DERIVED, INGEST, REF, INDEX_LIST, fact_file, fact_ticker

START = "2018-01-01"
PARALLEL = 8                                    # grouped-daily calls in flight (the paid plan has no cap; be civil)
UNPOSTED_COOLDOWN = 120                         # s: a session the feed has not posted is not re-asked more often (F5-heavy sessions)
RESETTLE_WINDOW = 7                             # sessions of tail to re-pull & overwrite (late volume settles within ~1-2; 7 is safe margin)
RESETTLE_COOLDOWN = 3600                        # s: hourly re-check catches the settle without re-hitting Polygon every page load
SPLITS_COOLDOWN = 3600                          # s: the splits feed is asked hourly
SPLITS_MARGIN_DAYS = 3                          # re-ask a little behind the cursor: Polygon can post a split record late
CANDLE_PARALLEL = 16                           # candle asks in flight (measured 2026-10-08: ~5.6 a second at 16, the plan has no cap)
RECHECK_RECENT = 7                             # the newest sessions, each asked again once it is due (candles_archive.due_again: after its day's end, and once a date)
RECHECK_DAYS = 30                              # every older month (a session for the whole market) asked again once this many days since its last ask
CANDLE_PASS_BUDGET = 600                       # s: a pass asks for candles at most this long - the daily sync is never held behind a long fill; the next pass derives the rest again
ABORT_AFTER = 5                                 # consecutive fetch failures that end this pass (network down: don't hammer 2,000 calls)
FACTS_REFRESH_DAYS = 30                         # a name's reference record is re-fetched after this long (share counts move on buybacks/offerings; Polygon updates from filings)

_lock = threading.Lock()                        # one sync at a time per process
FEED_ANSWERS = "feed_answers.json"              # THE FEED'S ANSWER ON RECORD, under the ingest's root: {"not_posted": {session: when the feed said so}}
NOT_SETTLED, NOT_ASKED, AWAITING = "not settled", "not asked yet", "awaiting the feed"   # THE STATES OF A SESSION AFTER THE LAST ONE HELD, named once (store_status's tail)


# ---------------------------------------------------------------- the fetcher --------------------------------
class Polygon:
    """The real fetcher: five questions asked of Polygon. A fake with the same five methods (_Fake) drives the rigs."""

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
        return (rs[0] if rs else {}), False            # {} = Polygon knows nothing about this symbol yet: asked again at the next pass (_sync_facts)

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


def needs():
    """WHAT THE WORLD'S MAKING NEEDS A PERSON TO HAVE GIVEN, ASKED NOW AS ITS PASS ASKS IT: the fetcher the pass asks the vendor with, made
    (Polygon, reading every setting it reads) -> None; settings.Missing naming the settings not given, or settings.Bad. Nothing is asked of
    the vendor. A setting the making goes on without (the filings' contact: its sweep's error, the prices made all the same) is not here."""
    Polygon()


def latest_expected_session(now_utc=None):
    """The last session whose close has passed by the instance's now (exchange_time.now: the wall clock, or the moment an instance is pinned
    at - a session closing after it has not closed there); holidays and early closes by the exchange's own schedule (2026-10-02 - it was the
    last weekday past 16:00, holiday-blind)."""
    now = now_utc or XT.now()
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


def places(root=None):
    """Where the ingest's root keeps its parts: (the candle archive, the candle store, the reference facts, the S&P list's replies) - the
    machine's (paths) for the ingest's own folder, beside a rig's temporary root otherwise."""
    root = Path(root or INGEST)
    if root == Path(INGEST):
        return Path(ARCHIVE), Path(DERIVED) / "store", Path(REF), Path(INDEX_LIST)
    return root.parent / "candles_archive", root.parent / "derived" / "store", root.parent / "cache" / Path(REF).name, root.parent / "cache" / Path(INDEX_LIST).name


def feed_answers(root=None):
    """THE FEED'S ANSWER ON RECORD -> {session: when the feed answered "not posted"}: one of the ingest's own records (FEED_ANSWERS under its root),
    written only by the sync that asks, read by every process; a session the archive comes to hold leaves it (the archive holding it is the
    feed's later answer, never a second record). A machine without the record has no answer on record."""
    return dict(_read_json(Path(root or INGEST) / FEED_ANSWERS, {}).get("not_posted") or {})


def _face(t):
    """A moment (nanoseconds) on the machine's own clock face, as the store's records stamp theirs (naive local)."""
    return XT.moment(t).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")


_TAIL_WORDS = {NOT_SETTLED: "settles at {at}", NOT_ASKED: "not asked yet (due since {at})",
               AWAITING: "not posted by the feed when asked at {at} (asked again every %d s)" % UNPOSTED_COOLDOWN}


def _clock_face(t):
    """A stamp of the machine's clock face as a person reads it in a line: month-day hour:minute."""
    return t.replace("T", " ")[5:16]


def tail_said(tail, most=3):
    """THE TAIL IN WORDS A PERSON READS, one table (the status, the chip, the audit say these): each session after the last held with its state
    and its moment - when it settles, since when its ask is due, when the feed said it had not posted it - and, where the market's reply holds
    it (store_status's "shown"), that the panes show it from the feed as of that reply's ask."""
    out = [e["session"] + (" shown from the feed as of %s ·" % _clock_face(e["shown"]) if e.get("shown") else "") + " " + _TAIL_WORDS[e["state"]].format(at=_clock_face(e["at"]))
           for e in tail[:most]]
    return "; ".join(out + ([f"and {len(tail) - most} more"] if len(tail) > most else []))


def shows(world_through, st, edge_session):
    """WHAT THE PANES SHOW: THE NEWEST SESSION SOMETHING HOLDS, the edge bounding it (the session of exchange_time.latest_traded, `edge_session`) and
    the holdings deciding it - the world's ended candles (world_through), the store's settled sessions (store_status's through), the market's
    newest reply (store_status's reply: its session, whether or not the calendar has closed it) - the settled holder first where two hold the
    same session -> {session, from: "world" | "store" | "feed", at: the reply's ask, entry: the session's tail entry (None while it is under
    way)}, or None when nothing is held. A session none of them holds is never shown, whatever the clock says."""
    rp = st.get("reply")
    held = [(world_through, 0, "world"), (st["through"], 1, "store"), (rp and rp["session"], 2, "feed")]
    held = [(d, -k, w) for d, k, w in held if d and d <= edge_session]
    if not held:
        return None
    d, _, w = max(held)
    if w != "feed":
        return {"session": d, "from": w}
    return {"session": d, "from": "feed", "at": rp["asked"], "entry": next((e for e in st["tail"] if e["session"] == d), None)}


def shows_said(sh, tail):
    """THE CHIP'S FACE, in the table's words: the session the panes show and where it comes from - the world's (the session alone), the store's
    ("settled"), the feed's: a closed session with its state; a session under way "the feed, <its delay> behind" (candles_archive.FEED_BEHIND,
    the delay's one owner) - never a stamp of the reply's ask, which the panes may have passed since this status was written (it is in the
    hover, reaches_said); the rest of the tail after it."""
    if sh is None:
        return "nothing held yet"
    if sh["from"] == "feed":
        e = sh.get("entry")
        words = sh["session"] + (" · the feed · " + _TAIL_WORDS[e["state"]].format(at=_clock_face(e["at"])) if e
                                 else " · the feed, %s behind" % XT.words(arc.FEED_BEHIND))
    else:
        words = sh["session"] + ("" if sh["from"] == "world" else " · settled")
    rest = [e for e in tail if e["session"] != sh["session"]]
    return words + (" · " + tail_said(rest) if rest else "")


def reaches_said(world_through, st):
    """HOW FAR EACH HOLDER REACHES, the chip's hover in the table's words: the world's ended candles, the store's settled sessions, the tail."""
    rp = st.get("reply")
    return "the world's ended candles through %s; the store's settled sessions through %s%s%s" % (
        world_through or "none", st["through"] or "none", ("; the feed's reply of %s asked at %s" % (rp["session"], _clock_face(rp["asked"]))) if rp else "",
        ("; " + tail_said(st["tail"])) if st["tail"] else "")


def store_status(root=None, target=None):
    """What IS (derived, never asserted): the calendar's sessions closed by the instance's now against the ones the candle archive holds for
    the whole market. EXPECTED: the ones settled by now (candles_archive.settled_at). MISSING: every one absent with a session held after it
    (a hole: it blocks every build). TAIL: every one absent after the last held, with its state (NOT_SETTLED, NOT_ASKED - due since its
    settling, AWAITING - the feed's "not posted" on record, feed_answers) and that state's moment; it blocks nothing, a build goes through the
    last held (sessions). A session is held as the instance can know it: closed by its now (a file of a later session is what the instance's
    now has not reached - THE INSTANCE'S MOMENT BOUNDS EVERY READ)."""
    root = Path(root or INGEST)
    cal = XT.Calendar.xnys()
    now_t = XT.inst(XT.now())
    sess = calendar(target)
    known = str(latest_expected_session())
    present = sorted(d for d in arc.held("1day", pf.MARKET, places(root)[0]) if d <= known)
    pset = set(present)
    last = present[-1] if present else None
    answers = feed_answers(root)
    absent = [d for d in sess if d not in pset]
    missing = [d for d in absent if last is not None and d < last]
    tail = []
    for d in absent:
        if last is not None and d < last:
            continue
        due = arc.settled_at(d, cal)
        if due > now_t:
            tail.append({"session": d, "state": NOT_SETTLED, "at": _face(due)})
        elif d in answers:
            tail.append({"session": d, "state": AWAITING, "at": answers[d]})
        else:
            tail.append({"session": d, "state": NOT_ASKED, "at": _face(due)})
    replies = [cstore.market_tail(z, places(root)[1]) for z in cstore.sizes(places(root)[0]) if cstore.market(z, places(root)[0])]   # THE MARKET'S REPLY: what the panes show of a session the store does not hold yet (none on a frozen instance, none once the pack holds it)
    replies = [r for r in replies if r is not None]
    reply = max(replies) if replies else None             # THE NEWEST REPLY (its session, then its ask): a holder of its session whether or not the calendar has closed it (shows)
    for e in tail:
        if reply is not None and reply[0] == e["session"]:
            e["shown"] = _face(reply[1])
    stray = sorted(pset - set(sess))                    # day files the calendar does not name: still real sessions
    return {"expected": sum(1 for d in sess if arc.settled_at(d, cal) <= now_t), "present": len(present), "missing": missing, "tail": tail,
            "stray": len(stray), "splits_read": sum(len(v) for v in (_read_json(root / "splits_feed.json", {}).get("rows") or {}).values()),
            "through": last, "target": str(target or latest_expected_session()),
            "reply": None if reply is None else {"session": reply[0], "asked": _face(reply[1])}}


def sessions(root=None, target=None):
    """The complete, ordered session list a build may rely on: the calendar's through the last session held (the tail after it waits for
    nothing to be built) - raises StoreIncomplete when the archive holds no session or lacks one before its last."""
    st = store_status(root, target)
    if not st["present"]:
        raise StoreIncomplete(f"the candle archive holds no whole-market session ({len(st['tail'])} closed: {tail_said(st['tail'], 1)})", [e["session"] for e in st["tail"]])
    if st["missing"]:
        raise StoreIncomplete(f"the candle archive is missing {len(st['missing'])} of {st['expected']} whole-market sessions ({st['missing'][0]}..{st['missing'][-1]})", st["missing"])
    return [d for d in calendar(target) if d <= st["through"]]


class StoreIncomplete(Exception):
    """The store cannot be built from: it lacks sessions the calendar names. Carries the list."""

    def __init__(self, msg, missing):
        super().__init__(msg)
        self.missing = list(missing)


def _tickers_index(root, fresh=()):
    """The store's ticker union (DASH form, e.g. BRK-B — the app's/ref's spelling): every security the candle store holds 1-day candles
    for, from the whole market's days (candle_store.refresh_market's state)."""
    st = cstore.market_state("1D", places(root)[1])
    return sorted(t.replace(".", "-") for t in st["tickers"])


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
    root = Path(root or INGEST)
    ref = Path(ref or places(root)[2])
    st = cstore.market_state("1D", places(root)[1])
    return dict(fs.status(Path(ref), sorted(t.replace(".", "-") for t in st["tickers"])), index_sessions=len(st["held"]))


def _fetch_ref(fetch, t, ref, now):
    """One name's reply, kept as a statement of the moment asked (reference.keep: only what it says that the statement before it did not;
    a reply without a fact says nothing new about it). Polygon's facts, one source: name, type, weighted_shares (the company-level count
    across every class, incl. non-float - populated for ~6k issuers), class_shares (this listing's own count - the whole for a single-class
    issuer or a fund), cik, sic, and whether the detail endpoint answered (the listing live). The dataset's `shares` is DERIVED from the two
    counts by ONE function (dataset_meta.company_shares). A name Polygon knows nothing about (neither endpoint answers) is one statement
    saying nothing, not live, asked again at every pass while it trades, until it says something (_sync_facts)."""
    raw, active = fetch.reference(t)
    return reference.keep(ref, t, reference.statement(raw, active, reference.moment_of(now)), now)


def _sync_facts(fetch, root, ref, now, progress, rep, fresh):
    """5. THE FACTS: make the reference store complete for every name the day store knows (and refresh the active
    names' records after FACTS_REFRESH_DAYS) — the same contract prices got: expected − present = the work,
    a few in flight, one atomic file each, resumable, progress in real counts, consecutive failures abort the pass."""
    tickers = _tickers_index(root, fresh)
    store = places(root)[1]
    held = cstore.market_state("1D", store)["held"]
    newest, cal = max(held, default=None), XT.Calendar.xnys()

    def trades_now(t):                                                # its newest candle is in the store's newest session: the day its start falls in (the one rule - its end is the next day's 00:00)
        rows = cstore.read_ints("1D", t.replace("-", "."), store)
        return len(rows) > 0 and cal.session_of(int(rows[-1, cstore.FIELDS.index("start")]))[0] == newest
    present = {fact_ticker(f) for f in os.listdir(ref) if f.endswith(".json") and not f.startswith("_")} if ref.exists() else set()   # the index is bookkeeping, not a record
    replies = arc.market_replies(places(root)[0], cal)                # THE MARKET'S WHOLE REPLY OF THE NEWEST SESSION THE ARCHIVE HOLDS: the securities it lists traded in it
    traded = arc.market_entries(max(replies), places(root)[0], cal) if replies else set()
    reply_at = int(max(replies.items())[1] * 1_000_000_000) if replies else None   # the moment that reply was asked
    missing = [t for t in tickers if t not in present]
    stale = []
    for t in tickers:                                                 # once per pass: every stamp (the status never does this)
        if t in present:
            r = reference.record(t, ref)
            if r is None:
                stale.append(t)                                       # unreadable -> re-fetch
                continue
            if not any(r[f] for f in reference.FACTS) and trades_now(t):   # AN EMPTY ANSWER IS NOT A FACT (2026-11-04: VMRK and SKYD were asked on their first day, before Polygon had them, and kept no name): one still trading has a statement to come, and a repeat writes nothing; ANTM, gone from the source and the market, waits for the cadence below like any other
                stale.append(t)
            elif reply_at is not None and reference.listed(r) and t.replace("-", ".") not in traded and _checked_before(fs.checked_at(ref, t), reply_at):   # A LISTING THAT STOPPED TRADING IS ASKED AGAIN (2026-11-10: CBZ, INDV, KVUE, LXP and RAMP, delisted 11-03, were asked 11-04 while the detail still answered and then waited 30 days - their lives open, the 1h and 4h reach held at their last candles): once a session after its last check
                stale.append(t)
            elif _due(fs.checked_at(ref, t), now, FACTS_REFRESH_DAYS * 86400):   # WHEN it was last checked lives beside the facts (2026-09-08), never in the record. A ticker not live today can be a new listing's tomorrow (AT, AZR, CHIP: a stranger's old name kept for months)
                stale.append(t)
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


def _checked_before(stamp, moment):
    """Was a name last checked before `moment` (epoch ns)? Never checked: yes. The stamp as fs keeps it (naive local, or with a zone)."""
    if not stamp:
        return True
    t = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.astimezone()
    return int(t.timestamp() * 1_000_000_000) < int(moment)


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
        root = Path(root or INGEST)
        arch = places(root)[0]
        if ref is None:                                             # the reference store lives beside the ingest's folder (a rig's temp root gets its own)
            ref = places(root)[2]
        return _sync(progress, root, fetch, now or dt.datetime.now(), target or latest_expected_session(), Path(ref), Path(arch))
    finally:
        _lock.release()


def _sync(progress, root, fetch, now, target, ref_root, arch):
    root.mkdir(parents=True, exist_ok=True)
    fetch = fetch or Polygon()
    rep = {"target": str(target), "fetched": 0, "unposted": [], "errors": [], "resettled": 0, "splits": [],
           "changed": False, "aborted": False, "started": now.isoformat(timespec="seconds")}
    store = places(root)[1]

    expected = calendar(target)                                       # 1. THE CALENDAR: the exchange's sessions through the target (exchange_time)
    cal = XT.Calendar.xnys()
    now_t = XT.inst(XT.now())

    # 2. THE DIFF: the sessions the candle archive holds no reply for, asked once each has held (its regular trading over plus the feed's
    #    delay), a few in flight, each reply kept as sent.
    held = arc.held("1day", pf.MARKET, arch, cal)
    answers = feed_answers(root)                                       # the feed's "not posted" on record: asked again once its cooldown has passed
    todo = [d for d in expected if d not in held and arc.settled_at(d, cal) <= now_t and _due(answers.get(d), now, UNPOSTED_COOLDOWN)]
    total = len(todo)
    done = 0
    if progress is not None:
        progress(0, total, "sessions")
    fresh = set()
    if todo:
        consecutive = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_keep_day, fetch, d, arch): d for d in todo}
            for f in as_completed(futs):
                d = futs[f]
                try:
                    if f.result() is not None:
                        rep["fetched"] += 1
                        fresh.add(d)
                    else:
                        rep["unposted"].append(d)                # the feed has not posted it yet: awaiting the feed (at the end) or missing (a hole); asked again after the cooldown
                        answers[d] = now.isoformat(timespec="seconds")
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

    # 3. RE-SETTLE the newest sessions (hourly): late prints and after-hours trades revise a session's volume for ~1-2 days after its
    #    close; a reply that says the same is a confirmation, a changed one a frame the store takes in.
    settle = _read_json(root / "settle.json", {})
    held = arc.held("1day", pf.MARKET, arch, cal)
    kept = {d: at for d, at in sorted(answers.items()) if d not in held}   # THE FEED'S ANSWER ON RECORD: a session held is the feed's later answer, its "not posted" leaves the record
    if kept != feed_answers(root):
        fileio.write_json(root / FEED_ANSWERS, {"not_posted": kept})
    recent = [d for d in expected[-RESETTLE_WINDOW:] if d in held and d not in fresh]
    if recent and not rep["aborted"] and _due(settle.get("last"), now, RESETTLE_COOLDOWN):
        errs = 0
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(_keep_day, fetch, d, arch): d for d in recent}
            for f in as_completed(futs):
                try:
                    if f.result():
                        rep["resettled"] += 1
                except Exception as e:
                    errs += 1
                    rep["errors"].append(f"resettle {futs[f]}: {str(e)[:120]}")
        if not errs:
            fileio.write_json(root / "settle.json", {"last": now.isoformat(timespec="seconds"), "window": RESETTLE_WINDOW})

    # 3b. ASKED AGAIN, THE WHOLE MARKET'S OLDER SESSIONS (Polygon revises candles after the fact): a session last asked
    #     more than RECHECK_DAYS ago is asked again (candle_work's OLD kind, one ask a session). The newest are step 3's.
    if not rep["aborted"] and held:
        due = [w[1] for w in candle_work("1day", [(pf.MARKET, START, max(held))], arch, kinds=("old",))]
        if due:
            with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
                for f in as_completed([ex.submit(_keep_day, fetch, d, arch) for d in due]):
                    try:
                        f.result()
                    except Exception as e:
                        rep["errors"].append(f"asked again: {str(e)[:120]}")
            rep["rechecked"] = len(due)

    # 3c. THE STORE: every security's 1-day file brought up to the archive (candle_store.refresh_market) - a session newly held or
    #     corrected changes rows, and the dataset rebuilds.
    before = cstore.market_state("1D", store).get("changed_at")
    try:
        st_m = cstore.refresh_market("1D", arch, store, progress=(lambda k, n: progress(k, n, "sessions into the candle store")) if progress is not None else None)
        if st_m is not None and st_m.get("changed_at") != before:
            rep["changed"] = True
    except Exception as e:
        rep["errors"].append(f"candle store: {type(e).__name__}: {str(e)[:160]}")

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
    if st["present"] and not st["missing"] and not rep["aborted"]:
        try:
            rep["facts"] = _sync_facts(fetch, root, ref_root, now, progress, rep, sorted(fresh))
        except Exception as e:
            rep["errors"].append(f"facts: {str(e)[:160]}")
    # 6./7. THE EDGAR FACTS for the fact universe (S&P point-in-time members + watchlist): earnings
    #    dates, then quarterly filings — after the reference records (they are where the CIK comes from), never
    #    on an aborted pass; each store under the same contract (expected − present = the work, atomic files,
    #    due-driven refresh, consecutive failures abort). Only the real fetcher does this (a rig's fake has no EDGAR).
    if st["present"] and not st["missing"] and not rep["aborted"] and rep["facts"] is not None and isinstance(fetch, Polygon):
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


def _keep_day(fetch, date, arch):
    """One session of the whole market asked and its reply kept in the candle archive as sent: True when it said something new (a frame),
    False when it said the same as the archive holds (a confirmation), None when Polygon has not posted the session (an empty reply for a
    whole market is a session not posted, never a session without trades: it is not kept)."""
    reply = fetch.grouped(date)
    if not pf.results(reply):
        return None
    return arc.add(reply, arch)


# ---------------------------------------------------------------- the candles that must exist --------------------


def candle_work(size, stretches, arch=None, now_t=None, cal=None, now_s=None, kinds=("missing", "recent", "old")):
    """WHAT MUST BE ASKED (2026-10-08, the contract the sessions have: expected - present = the work; and candles are checked
    periodically, as Polygon revises them): for each (scope, first, last) stretch - a security as Polygon names it (or the whole market) and the dates
    it carried that name - over its sessions from max(first, START) to last whose data has ended (candles_archive.settled_at):
      1. MISSING - the sessions no reply holds settled, newest months first;
      2. RECENT - the newest RECHECK_RECENT sessions of the calendar, each last asked before the moment it is due again
         (candles_archive.due_again), asked again as one, the first due to the last;
      3. OLD - a month whose sessions were last asked more than RECHECK_DAYS days ago, asked again, the longest unasked first.
    One ask per scope and month (the whole market: per session, its endpoint's unit). An answer that says nothing new is kept as a
    confirmation (candles_archive.add), so the next pass knows it was asked. `kinds` picks among the three."""
    import bisect
    cal = cal or XT.Calendar.xnys()
    now_t = XT.inst(XT.now()) if now_t is None else now_t
    now_s = time.time() if now_s is None else now_s
    arch = Path(arch) if arch is not None else ARCHIVE
    ready = arc.settled_by(now_t, cal)                              # the sessions whose data has ended are the calendar's first `ready`; below, a session is its place there, named as an ask is handed out
    recent_from = ready - RECHECK_RECENT
    due = arc.due_again(now_t, cal) / XT.NS                         # in the asked moments' unit, epoch seconds
    months = np.unique([d[:7] for d in cal.dates], return_inverse=True)[1]
    missing, recent, old = [], [], []
    for scope, a, b in stretches:                                   # b None: an open stretch, through the newest session whose data has ended
        lo = bisect.bisect_left(cal.dates, max(a, START))
        hi = ready if b is None else min(ready, bisect.bisect_right(cal.dates, b))
        if hi <= lo:
            continue
        k0, held, asked = arc.by_session(size, scope, arch, cal)    # the pack's own arrays, read as they are: a name with nothing to ask costs a few comparisons
        lacks, last = np.ones(hi - lo, dtype=bool), np.zeros(hi - lo)
        i, j = max(lo, k0), min(hi, k0 + len(held))
        if i < j:
            lacks[i - lo:j - lo], last[i - lo:j - lo] = held[i - k0:j - k0] < 0, asked[i - k0:j - k0]
        since = now_s - last
        overdue = last < due[lo:hi]                                 # asked before the moment a change is known to be there by
        rec = ~lacks & (np.arange(lo, hi) >= recent_from) & overdue
        rest = ~lacks & ~rec
        if not (lacks.any() or rec.any() or (rest & (since > RECHECK_DAYS * 86400)).any()):
            continue
        unit = np.arange(lo, hi) if scope == pf.MARKET else months[lo:hi]

        def spans(of):
            """Each unit's sessions among `of`, in time order: (the unit, its first session's place, its last's)."""
            at = np.flatnonzero(of)
            cuts = np.flatnonzero(np.diff(unit[at], prepend=-1))
            return [(int(unit[at[x]]), lo + int(at[x]), lo + int(at[y - 1])) for x, y in zip(cuts, [*cuts[1:], len(at)])]
        gone = spans(lacks)
        missing += [(scope, x, y) for _u, x, y in gone]
        again = (lo + np.flatnonzero(rec)).tolist()
        if again:
            recent += [(scope, x, x) for x in again] if scope == pf.MARKET else [(scope, again[0], again[-1])]
        filled = {u for u, _x, _y in gone}                          # a month with a session missing is asked for that first
        for u, x, y in spans(rest):
            seen = float(last[x - lo:y + 1 - lo][rest[x - lo:y + 1 - lo]].min())
            if u not in filled and now_s - seen > RECHECK_DAYS * 86400:
                old.append((seen, (scope, x, y)))
    missing.sort(key=lambda w: (months[w[1]], w[0]), reverse=True)
    old.sort(key=lambda x: x[0])
    work = (missing if "missing" in kinds else []) + (recent if "recent" in kinds else []) + ([w for _seen, w in old] if "old" in kinds else [])
    return [(scope, cal.dates[x], cal.dates[y]) for scope, x, y in work]


def _unasked(work):
    """An ask nobody keeps a list of (a caller with no work under way to say: a rig, a reader)."""
    return contextlib.nullcontext()


def live_market(size, cal=None, fetch=None, piece=_unasked):
    """THE WHOLE MARKET'S REPLY FOR THE SESSION UNDER WAY, BROUGHT CURRENT (2026-11-01; 2026-11-04, one file on the machine): asked again once older than the feed's candle length and laid as the store's one reply (candle_store.put_reply), which every
    process maps and every name's session under way is a slice of; the refresh's feed is its one asker (live_feed), one at a time across processes. -> (the trading day, asked_at); the Unread when the
    feed's last ask failed (_asked: kept beside the reply and said where a reader reads it, never raised); or None when today is no trading day, the hour is one no candle can
    arrive in, the day is settled in the pack or the instance is frozen. AN ASK'S ANSWER STANDS FOR THE FEED'S CANDLE LENGTH, A REPLY OR A FAILURE: a failure is asked again once it is that old,
    as a reply is. `fetch(archive size, scope)`: the ask (a rig's stand-in). `piece(work)`: its
    caller's work under way (the refresh's doing) - A PIECE IS BORN WHERE THE VENDOR IS ASKED, around the ask and its laying alone: a look that finds
    the answer current, no candle able to arrive, the day held or the instance frozen asks nothing and is no work."""
    import candle_store as cs
    if XT.frozen():
        return None
    cal = cal or XT.Calendar.xnys()
    now = XT.now_ns()
    pa = XT.parts_at(cal, now - arc.FEED_DELAY)                        # the trading day the feed's reach lies in; None: no candle can arrive now
    if pa is None:
        return None
    label = XT.label_at(cal, now - arc.FEED_DELAY)                     # that trading day as the feed and the store name it: the calendar's label
    if label in (cs.market_state(size).get("held") or {}):
        return None

    def current():
        cur = cs.market_tail(size)
        if cur is not None and cur[0] == label and now - cur[1] <= arc.FEED_LEN:
            return cur
        un = cs.unread_of(size, pf.MARKET)
        return un if un is not None and un["session"] == label and now - un["asked"] <= arc.FEED_LEN else None
    if current() is not None:
        return current()
    with fileio.FileLock(cs.reply_lock(size)):
        if current() is not None:
            return current()
        def lay(asked, cands, rows):
            cs.put_reply(size, label, pa[0], asked, [c["T"] for c in cands], rows)
            return label, asked
        with piece("the market's reply"):
            return _asked(size, pf.MARKET, label, cal, fetch or (lambda sz, sc: pf.candles(sz, sc, label, label, pf.key())), lay)


def live_feed(cal=None, fetch=None, piece=_unasked):
    """THE MARKET'S REPLIES KEPT CURRENT: each size kept as whole-market replies brought up (live_market), each ask a piece of `piece`'s caller's
    work. The refresh's own, a step at a time; a reader asks nothing. -> {size: its answer} (live_market's: a failure among them an Unread)."""
    import candle_store as cs
    return {size: live_market(size, cal, fetch, piece) for size in cs.sizes() if cs.market(size)}


def live_tail(size, scope, cal=None, fetch=None):
    """THE SESSION UNDER WAY INTO THE STORE (the feed's reply received and added to the one format, read by the
    lowest level): today's candles of a record asked of the feed by the name's own - and written as the file's tail (candle_store.tail), replaced by the next ask and finally by the settled rows (a record kept as whole-market replies is the market's one
    reply's: live_market, asked here never). The
    reply reaches as far as the ask moment less the feed's delay, or its last candle's end when that is earlier. -> the count of candles laid; the Unread
    when the ask or its laying failed (_asked); nothing when today is
    no trading day or the hour is one no candle can arrive in. `fetch(archive size, scope)`: the ask (a rig's stand-in)."""
    import candle_store as cs
    cal = cal or XT.Calendar.xnys()
    now = XT.now_ns()
    pa = XT.parts_at(cal, now - arc.FEED_DELAY)                        # the trading day the feed's reach lies in; None: no candle can arrive now
    if pa is None:
        return None
    label = XT.label_at(cal, now - arc.FEED_DELAY)                     # that trading day as the feed and the store name it: the calendar's label

    def lay(asked, cands, rows):
        reach = asked - arc.FEED_DELAY
        if len(rows):
            reach = min(reach, int(rows[:, 1].max()))
        cs.tail(size, scope, label, pa[0], rows, reach, asked)
        return len(rows)
    return _asked(size, scope, label, cal, fetch or (lambda sz, sc: pf.candles(sz, sc, label, label, pf.key())), lay)


def _asked(size, scope, label, cal, ask, lay):
    """ONE ASK OF THE FEED FOR THE SESSION UNDER WAY AND ITS LAYING (2026-12-15): the reply asked (ask(archive size, scope)), the session's
    candles chosen from it by the archive's one rule (candles_archive.in_sessions - the vendor's reply for a date begins the evening before, and a
    candle of another trading day, or of none, is not this session's: the settled path cuts a frame the same way), encoded and laid
    (lay(asked, candles, rows)) -> lay's answer. A FAILURE ASKING OR LAYING IS THE FEED'S ANSWER, NEVER SWALLOWED: its words untouched, kept
    beside the answer it stands for (candle_store.unread - read by every process that reads the session under way, and said at the pane
    that asked), and one line in this process's log for each ask that failed -> the Unread."""
    import candle_store as cs
    asked = XT.now_ns()                                                # the moment asked, until the reply names its own
    try:
        rep = ask(cs.archive_size(size), scope)
        asked = int(rep["asked_at"] * XT.NS)
        cands = arc.in_sessions(pf.results(rep), [label], cal)[label]
        return lay(asked, cands, cs.encode(cands, size, "the feed %s %s" % (size, scope), cal))
    except Exception as e:
        words = "%s: %s" % (type(e).__name__, e)
        print("the feed: %s %s of %s asked at %s failed - %s" % (scope, size, label, XT.wall(asked, True), words), flush=True)
        return cs.unread(size, scope, label, asked, words)


def sync_candles(size, stretches, progress=None, arch=None, fetch=None, budget=CANDLE_PASS_BUDGET, now_t=None, now_s=None, kinds=("missing", "recent", "old")):
    """THE CANDLES THAT MUST EXIST, ASKED (2026-10-08): candle_work's asks, CANDLE_PARALLEL at a time, each reply kept in the candle
    archive as sent; asks stop being started once `budget` seconds have passed (the rest is derived again next pass). Consecutive
    failures end the pass (the network is down). progress(done, total, phase). Returns the report."""
    fetch = fetch or Polygon()
    arch = Path(arch) if arch is not None else ARCHIVE
    work = candle_work(size, stretches, arch, now_t, now_s=now_s, kinds=kinds)
    rep = {"size": size, "work": len(work), "asked": 0, "kept": 0, "errors": [], "aborted": False, "budget_spent": False}
    try:
        arc.keep(arch)                                                      # the packs of these stretches were looked at: what was learned is left for the next process
    except Exception as e:                                                  # no ask waits for it: said, and left by the next pass
        rep["errors"].append("what is known of the packs was not kept: %s: %s" % (type(e).__name__, str(e)[:120]))
    phase = "months of %s candles" % XT.words(XT.size_named(*pf.SIZES[size]))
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
    led = _read_json(Path(root or INGEST) / "splits_feed.json", {})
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
        self.blank = set()                                            # tickers whose reply no longer states the share counts
        self.unposted = set()
        self.bump = {}                                                # date -> volume delta on AAA
        self.split_list = []                                          # split records
        self.post_split = {}                                          # ticker -> {"from", "factor"}: the bars from the split day on trade at the new scale (RAW, as a real split looks in the store)
        self.n_grouped = 0
        self.asked_at = None                                          # candle asks: when the fake says it was asked (None = now)
        self.quiet = set()                                            # (scope, session): a session the security traded nothing in - its candle ask answers no candle of it
        self.bump_candles = 0.0                                       # candle asks: a revision - every price this much higher

    def bar(self, t, d, raw=False):
        """The world's bar for (t, d), AS TRADED (the store is raw); `raw` = before any rigged split."""
        i = self.sessions.index(d) + 1
        j = self.tickers.index(t) + 1
        base = float(j * 10 + i)                                      # e.g. AAA d1 = 11.0
        b = {"T": t, "t": XT.Calendar.xnys().close(d) // 1_000_000, "o": base, "h": base + 0.5, "l": base - 0.5, "c": base + 0.25, "v": float(1000 * j * i + self.bump.get(d, 0) * (t == "AAA")),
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
            if (scope, d) in self.quiet:
                continue
            for m, px in ((cal.open(d), 10.0 + self.bump_candles), (XT.span(cal, cal.close(d) - 1, "1m")[0], 10.5 + self.bump_candles)):   # the session's first and last 1-minute candles
                bars.append({"t": m // 1_000_000, "o": px, "h": px, "l": px, "c": px, "v": 100.25, "vw": px, "n": 3})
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
        if ticker in self.blank:                                      # rigged: Polygon no longer states this listing's share counts
            return {"name": f"{ticker} Inc.", "type": "CS", "cik": f"{j:010d}", "sic_code": "7372"}, True
        return {"name": f"{ticker} Inc.", "type": "CS" if ticker != "SPY" else "ETF", "weighted_shares_outstanding": 1e6 * j,
                "share_class_shares_outstanding": 1e6 * j, "cik": f"{j:010d}", "sic_code": "7372"}, True

    def identity(self, ticker, date):
        """WHO THE TICKER WAS ON A DATE (Polygon.identity): in this world each name is one security for good - its id and its company
        number from its place in the list, and nothing more (its name and type are reference facts, reference()'s); {} for a name the
        world does not hold."""
        self.calls.append(("identity", ticker, date))
        pt = ticker.replace("-", ".")
        if pt not in self.tickers:
            return {}
        j = self.tickers.index(pt) + 1
        return {"composite_figi": "FAKEFIGI%04d" % j, "cik": f"{j:010d}"}


def _selftest():
    import shutil
    import scratch
    fails = []
    S = [f"2020-01-{d:02d}" for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17)]     # the exchange's sessions of 2-17 January 2020
    start_was = globals()["START"]; globals()["START"] = S[0]           # the calendar's window: the rig world's first session
    now = dt.datetime(2020, 1, 17, 18, 0, 0)
    tgt = dt.date(2020, 1, 17)
    td = Path(scratch.folder(prefix="orchard-ingest-"))

    def fresh(name):                                                  # a rig root of its own: the ingest's folder, its archive and its store beside it
        return td / name / "ingest"

    def days_of(t, root_, field="c"):                                 # the candle store's 1-day column of a security, in the store's units
        arch_, store_ = places(root_)[:2]
        return list(cstore.read("1D", t, 0, 2 ** 62, arch_, store_)[field])
    root = fresh("a")
    arch = places(root)[0]
    try:
        # (a) empty store -> exactly the calendar's sessions are requested, all land: every reply kept as sent, every security's days in the
        #     candle store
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
        st = store_status(root, tgt)
        if st["missing"] or st["present"] != 12 or st["expected"] != 12:
            fails.append(f"store_status after cold sync: {st}")
        # THE INSTANCE'S MOMENT BOUNDS WHAT THE STORE HOLDS: an instance pinned at 14 January 18:00 New York (the clock pinned as the rigs pin it,
        # exchange_time._PINNED) expects the 14th, the last session closed by then, and holds the sessions closed by then - the day files of the
        # 15th to the 17th on disk are what its now has not reached
        pin_was = XT._PINNED
        try:
            XT._PINNED = str(XT.et("2020-01-14", "18:00") // 1_000_000)
            exp_at, st_at = latest_expected_session(), store_status(root)
        finally:
            XT._PINNED = pin_was
        if exp_at != dt.date(2020, 1, 14) or st_at["through"] != "2020-01-14" or st_at["present"] != 9 or st_at["target"] != "2020-01-14" or st_at["missing"]:
            fails.append(f"THE INSTANCE'S MOMENT BOUNDS WHAT THE STORE HOLDS: pinned at 2020-01-14 18:00 it expects {exp_at} (not 2020-01-14), holds through {st_at['through']} ({st_at['present']} sessions, not 9), target {st_at['target']}, missing {st_at['missing']}")
        held_a = arc.held("1day", pf.MARKET, arch)
        n_a = arc.count("1day", pf.MARKET, arch)
        if sorted(held_a) != S or n_a != 12 or any(arc.read("1day", pf.MARKET, d, d, arch) != [fk.bar(t, d) for t in fk.tickers] for d in S):
            fails.append(f"the cold sync did not keep every session's reply as sent: held {sorted(held_a)}, {n_a} frames")
        bad_days = [t for t in fk.tickers if days_of(t, root) != [fk.bar(t, d)["c"] for d in S]]
        cc_vw = days_of("CCC", root, "vw")
        if bad_days or not all(x != x for x in cc_vw) or _tickers_index(root) != sorted(t.replace(".", "-") for t in fk.tickers):
            fails.append(f"the candle store does not hold every security's days as sent: {bad_days} CCC vw {cc_vw[:2]}")
        # a second sync now: the re-settle re-requests the last 7, each answer the same - confirmations, nothing changed
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if got != S[-RESETTLE_WINDOW:] or rep["resettled"] != 0 or rep["changed"]:
            fails.append(f"re-settle should re-request exactly the last {RESETTLE_WINDOW} and change nothing: {got} / {rep['resettled']} / {rep['changed']}")
        # (e) settle: a bumped volume in the tail is re-pulled - one newer frame in the archive, the store's day replaced in place
        #     ...and a sync asks the list of the whole market's older sessions alone: its newest are the re-settle's
        fk.bump = {S[-3]: 5000}; fk.calls.clear()
        real_cw, kinds_m = candle_work, []
        globals()["candle_work"] = lambda *a, **k: kinds_m.append((a[1][0][0], k.get("kinds"))) or real_cw(*a, **k)
        try:
            rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=RESETTLE_COOLDOWN + 2), target=tgt)
        finally:
            globals()["candle_work"] = real_cw
        if kinds_m != [(pf.MARKET, ("old",))] or sorted(c[1] for c in fk.calls if c[0] == "grouped") != S[-RESETTLE_WINDOW:]:
            fails.append(f"a sync asks the market's older sessions and re-settles its newest: {kinds_m}, {[c for c in fk.calls if c[0] == 'grouped']}")
        v = days_of("AAA", root, "v")[S.index(S[-3])]
        if rep["resettled"] != 1 or v != 1000 * 1 * (S.index(S[-3]) + 1) + 5000 or not rep["changed"]:
            fails.append(f"settle: resettled={rep['resettled']} AAA volume={v}")
        fr_e = list(arc.bodies("1day", pf.MARKET, arch).values())          # the frames with candles (re-asks that said the same are confirmations)
        if len(fr_e) != 13 or fr_e[-1]["asked"] != {"from": S[-3], "to": S[-3]} or arc.read("1day", pf.MARKET, S[-3], S[-3], arch)[0]["v"] != fk.bar("AAA", S[-3])["v"]:
            fails.append(f"a revised session is one newer frame in the archive, read in place of the old: {len(fr_e)} frames")
        # (g) THE SPLIT FEED IS A FACT, THE STORE STAYS RAW (2026-09-22): a 2-for-1 on BBB executed on S[10] - the feed records it, no stored
        #     candle is touched, a second pass inside the cooldown does not re-read the feed, one after it reads only from the cursor
        fk.split_list = [{"id": "SPLIT1", "ticker": "BBB", "execution_date": S[10], "split_from": 1, "split_to": 2}]
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=4 * RESETTLE_COOLDOWN), target=tgt)
        if rep["splits"] != ["SPLIT1"] or split_feed(root) != {"BBB": [(S[10], 0.5)]}:
            fails.append(f"the split feed was not recorded: {rep['splits']} {split_feed(root)}")
        if days_of("BBB", root)[0] != fk.bar("BBB", S[0])["c"]:
            fails.append("a raw stored candle was altered by a split")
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
        # (h) a security's file of another format in the candle store: a reader says so (A READER NEVER WRITES A NAME'S FILE, 2026-11-04), the refresh writes it again from the archive, nothing asked of Polygon
        pth = cstore.path_of("1D", "BBB", places(root)[1]); buf = bytearray(pth.read_bytes()); buf[:4] = b"OCS0"; pth.write_bytes(bytes(buf))
        fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=5 * RESETTLE_COOLDOWN), target=tgt)
        said_h = None
        try:
            days_of("BBB", root)
        except ValueError as ex:
            said_h = str(ex)
        cstore.bring_up(lambda *_: None, *places(root)[:2], asked=list(cstore.WANTED_FILES))
        if said_h is None or days_of("BBB", root) != [fk.bar("BBB", d)["c"] for d in S] or [c for c in fk.calls if c[0] == "grouped" and c[1] not in S[-RESETTLE_WINDOW:]]:
            fails.append(f"a store file of another format was not said at the reader and written again by the refresh: {said_h} {days_of('BBB', root)}")
        # (j) a busy lock is reported, not queued
        _lock.acquire()
        try:
            if sync(root=root, fetch=fk, now=now, target=tgt) != {"busy": True}:
                fails.append("a concurrent sync did not report busy")
        finally:
            _lock.release()
        # (b) HOLES: two sessions in the middle the feed has not posted - missing (not awaiting: not at the end), sessions() refuses naming them;
        #     posted later, exactly those two are asked after the cooldown and the store is complete
        root = fresh("b")
        fk = _Fake(S); fk.unposted = {S[2], S[6]}
        rep = sync(root=root, fetch=fk, now=now, target=tgt)
        st_b = store_status(root, tgt)
        try:
            sessions(root, tgt)
            refused = None
        except StoreIncomplete as e:
            refused = e.missing
        if st_b["missing"] != [S[2], S[6]] or refused != [S[2], S[6]] or st_b["tail"] or sorted(feed_answers(root)) != [S[2], S[6]]:
            fails.append(f"holes: missing {st_b['missing']} refused {refused}")
        fk.unposted = set(); fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped" and c[1] not in S[-RESETTLE_WINDOW:])
        if got != [S[2]] or rep["fetched"] != 2 or sessions(root, tgt) != S or days_of("AAA", root) != [fk.bar("AAA", d)["c"] for d in S]:
            fails.append(f"holes: requested {got}, fetched {rep['fetched']}")
        # (c) interrupted run: the fetcher dies after 4 grouped calls -> 4 sessions kept, each reply whole; the next run asks exactly the rest.
        # ONE worker for this pass: the abort counts CONSECUTIVE failures in completion order (with 8 workers a success inside the run resets
        # the count - 1 green run in 6, 2026-09-08). Sequential = submission order.
        root = fresh("c")
        fk = _Fake(S); fk.fail_after = 4
        par = globals()["PARALLEL"]; globals()["PARALLEL"] = 1
        try:
            rep = sync(root=root, fetch=fk, now=now, target=tgt)
        finally:
            globals()["PARALLEL"] = par
        have = sorted(arc.held("1day", pf.MARKET, places(root)[0]))
        if len(have) != 4 or not rep["errors"] or not rep["aborted"] or any(len(arc.read("1day", pf.MARKET, d, d, places(root)[0])) != len(fk.tickers) for d in have):
            fails.append(f"interrupted: {len(have)} sessions, errors={len(rep['errors'])}, aborted={rep['aborted']}")
        fk.fail_after = None; fk.calls.clear()
        rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
        got = sorted(c[1] for c in fk.calls if c[0] == "grouped")
        if [d for d in got if d not in have] != [d for d in S if d not in have] or rep["missing"] != 0:
            fails.append(f"resume requested {got} instead of the {12 - len(have)} remaining")
        # (d) THE STATES OF A SESSION THE ARCHIVE DOES NOT HOLD (derived from AWAITING THE FEED), the clock set as the rigs pin it (exchange_time._PINNED):
        #     closed and not settled - not expected, not asked, the build through the session before; settled and not asked - due since its
        #     settling, blocking nothing; asked and not posted - the feed's answer on record, read by a SECOND process as awaiting, not re-asked
        #     inside its cooldown; posted later - held, and its "not posted" leaves the record
        root = fresh("d")
        fk = _Fake(S)
        cal_d = XT.Calendar.xnys()
        due = arc.settled_at(S[-1], cal_d)
        pin_was = XT._PINNED
        try:
            XT._PINNED = str(cal_d.close(S[-1]) // 1_000_000 + 1)          # a millisecond after its close
            rep = sync(root=root, fetch=fk, now=now, target=tgt)
            st_d = store_status(root, tgt)
            if (("grouped", S[-1]) in fk.calls or st_d["missing"] or st_d["tail"] != [{"session": S[-1], "state": NOT_SETTLED, "at": _face(due)}]
                    or st_d["expected"] != len(S) - 1 or sessions(root, tgt) != S[:-1] or "settles at" not in tail_said(st_d["tail"])):
                fails.append(f"A SESSION CLOSED AND NOT SETTLED IS NOT EXPECTED: asked {('grouped', S[-1]) in fk.calls}, {st_d}")
            XT._PINNED = str(-(-due // 1_000_000))                          # its settling
            st_d = store_status(root, tgt)
            if st_d["missing"] or st_d["tail"] != [{"session": S[-1], "state": NOT_ASKED, "at": _face(due)}] or st_d["expected"] != len(S) or sessions(root, tgt) != S[:-1]:
                fails.append(f"A SESSION SETTLED AND NOT ASKED IS NOT ASKED YET, DUE SINCE ITS SETTLING, AND BLOCKS NOTHING: {st_d}")
            fk.unposted = {S[-1]}; fk.calls.clear()
            rep = sync(root=root, fetch=fk, now=now, target=tgt)
            import subprocess
            second = subprocess.run([sys.executable, "-c", "import sys, json; sys.path.insert(0, sys.argv[1]); import exchange_time as XT, ingest, datetime as dt; "
                                     "XT._PINNED = sys.argv[3]; ingest.START = sys.argv[4]; st = ingest.store_status(sys.argv[2], dt.date.fromisoformat(sys.argv[5])); "
                                     "print(json.dumps([st['tail'], st['missing'], ingest.sessions(sys.argv[2], dt.date.fromisoformat(sys.argv[5]))]))",
                                     str(Path(__file__).resolve().parent), str(root), XT._PINNED, S[0], str(tgt)], capture_output=True, text=True, timeout=300)
            seen = json.loads(second.stdout.strip().splitlines()[-1]) if second.returncode == 0 and second.stdout.strip() else second.stderr[-400:]
            if (rep["unposted"] != [S[-1]] or rep["missing"] != 0 or rep["through"] != S[-2] or S[-1] in arc.held("1day", pf.MARKET, places(root)[0])
                    or seen != [[{"session": S[-1], "state": AWAITING, "at": now.isoformat(timespec="seconds")}], [], S[:-1]]):
                fails.append(f"A SESSION THE FEED ANSWERED NOT POSTED IS AWAITING THE FEED TO EVERY PROCESS (a second one read {seen}): {rep}")
            fk.calls.clear()
            sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=10), target=tgt)
            if ("grouped", S[-1]) in fk.calls:
                fails.append("an unposted session was re-asked inside its cooldown")
            fk.unposted = set(); fk.calls.clear()
            rep = sync(root=root, fetch=fk, now=now + dt.timedelta(seconds=UNPOSTED_COOLDOWN + 1), target=tgt)
            st_d = store_status(root, tgt)
            if rep["fetched"] != 1 or rep["missing"] != 0 or st_d["tail"] or feed_answers(root) or sessions(root, tgt) != S:
                fails.append(f"an unposted session did not land after the cooldown, or its answer stayed on record: {rep} {feed_answers(root)}")
        finally:
            XT._PINNED = pin_was
        # (d2) WHAT THE PANES SHOW IS THE SERVER'S TO SAY: the market's reply holding the session after the last held (candle_store.market_tail) is
        #      the tail entry's "shown" - the moment that reply was asked - and its words say so; no reply, nothing shown
        root = fresh("d2")
        fk = _Fake(S); fk.unposted = {S[-1]}
        sync(root=root, fetch=fk, now=now, target=tgt)
        st_b = store_status(root, tgt)
        bare = st_b["tail"]
        z = [z for z in cstore.sizes(places(root)[0]) if cstore.market(z, places(root)[0])][0]
        asked_r = XT.now_ns()
        cstore.put_reply(z, S[-1], XT.Calendar.xnys().open(S[-1]), asked_r, list(fk.tickers),
                         cstore.encode([fk.bar(t, S[-1]) for t in fk.tickers], z, "the rig's reply", XT.Calendar.xnys()), places(root)[1])
        st_r = store_status(root, tgt)
        shown = st_r["tail"]
        if st_r["reply"] != {"session": S[-1], "asked": _face(asked_r)} or st_b["reply"] is not None:
            fails.append(f"THE NEWEST REPLY IS THE STATUS'S OWN HOLDER (store_status's reply, the tail's shown read from it): {st_r['reply']}")
        if (len(bare) != 1 or "shown" in bare[0] or len(shown) != 1 or shown[0].get("shown") != _face(asked_r)
                or "%s shown from the feed as of %s · not posted by the feed" % (S[-1], _face(asked_r).replace("T", " ")[5:16]) not in tail_said(shown)):
            fails.append(f"THE MARKET'S REPLY HOLDING THE SESSION AFTER THE LAST HELD IS SAID IN THE TAIL: without {bare}, with {shown} - {tail_said(shown)}")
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
        root = fresh("a")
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
        if [c["t"] for c in arc.read("1minute", "BBB.C", S[3], S[5], arch2)] != sorted(m // 1_000_000 for d in S[3:6] for m in (XT.Calendar.xnys().open(d), XT.span(XT.Calendar.xnys(), XT.Calendar.xnys().close(d) - 1, "1m")[0])):
            fails.append("the kept 1-minute candles are not the ones sent")
        fk.calls.clear()
        rep = sync_candles("1minute", stretches, arch=arch2, fetch=fk)
        if [c for c in fk.calls if c[0] == "candles"] or rep["work"] != 0:
            fails.append("a second pass asked for candles the archive holds")
        # THE PASS THAT LOOKS AT EVERY PACK LEAVES WHAT IT LEARNED: a process just born opens no pack to find there is nothing to ask; a table that
        # cannot be written is said, and the asks are made
        opened_l, open_l = [], fileio.open_read
        for p_ in (arch2 / rep["size"]).glob("*.pack"):
            st_ = os.stat(p_)
            os.utime(p_, ns=(st_.st_atime_ns, st_.st_mtime_ns - 10 * fileio.TICK))
        arc._SCAN.clear(), arc._TOLD.clear()
        sync_candles(rep["size"], stretches, arch=arch2, fetch=fk)
        arc._SCAN.clear(), arc._TOLD.clear()
        fileio.open_read = lambda p_, *a: (opened_l.append(Path(p_).suffix), open_l(p_, *a))[1]
        try:
            rep = sync_candles(rep["size"], stretches, arch=arch2, fetch=fk)
        finally:
            fileio.open_read = open_l
        if opened_l != [".told"] or rep["work"] != 0:
            fails.append(f"a process just born opened files to learn that no pack had moved: {opened_l}")
        keep_was, arc.keep = arc.keep, lambda root=None: (_ for _ in ()).throw(OSError("no room"))
        fk.calls.clear()
        try:
            rep = sync_candles(rep["size"], [("KEP", S[3], S[5])], arch=arch2, fetch=fk)
        finally:
            arc.keep = keep_was
        if rep["kept"] != 1 or not any("no room" in e for e in rep["errors"]):
            fails.append(f"what is known of the packs could not be kept: the asks are made and it is said ({rep})")
        cal_l = XT.Calendar.xnys()
        mid = cal_l.open(S2[-1]) // XT.NS + 3600                          # asked (epoch seconds) an hour into the last session
        fk.asked_at = mid
        sync_candles("1minute", [("CCC", S2[0], S2[-1])], arch=arch2, fetch=fk, now_t=(mid + 600) * XT.NS)
        fk.asked_at = None
        fk.calls.clear()
        rep = sync_candles("1minute", [("CCC", S2[0], S2[-1])], arch=arch2, fetch=fk)
        if [c[2:] for c in fk.calls if c[0] == "candles"] != [("CCC", S2[-1], S2[-1])]:
            fails.append(f"a session asked inside its hours was not asked again once its data ended: {[c[2:] for c in fk.calls if c[0] == 'candles']}")
        # (m) ASKED AGAIN (Polygon revises candles after the fact): 31 days on, every month is asked again once, the
        #     unchanged answers kept as confirmations (no candles stored twice) and nothing asked the next pass; the newest sessions of the
        #     calendar are asked again as one ask once they are due, a changed answer kept as a frame
        t_now = time.time()
        fk.calls.clear()
        fk.asked_at = t_now + 31 * 86400
        rep = sync_candles("1minute", stretches, arch=arch2, fetch=fk, now_s=t_now + 31 * 86400)
        asked_m = sorted(c[2:] for c in fk.calls if c[0] == "candles")
        nbody = len(arc.bodies("1minute", "AAA", arch2))
        fk.calls.clear()
        rep2 = sync_candles("1minute", stretches, arch=arch2, fetch=fk, now_s=t_now + 31 * 86400 + 60)
        if asked_m != [("AAA", jan[0], jan[-1]), ("AAA", S2[0], S2[-1]), ("BBB.C", S[3], S[5])] or rep["kept"] != 0 or nbody != 2 or [c for c in fk.calls if c[0] == "candles"]:
            fails.append(f"31 days on: asked {asked_m}, new frames {rep['kept']}, AAA frames with candles {nbody}")
        calx = XT.Calendar.xnys()
        # ...the newest sessions, over a week in which New York's clock goes forward (Sunday 2025-03-09, 02:00 to 03:00); the moments in UTC by hand
        fk.asked_at = None
        fri = calx.index("2025-03-07")
        day_ = lambda k: calx.dates[fri + k]
        rs = [("RCN", day_(-20), None)]

        def pass_at(s_, stretches_=rs):
            """A pass at a moment (UTC), the vendor's fake answering then: (what it asked, how many answers said something new)."""
            at_ = XT.inst(dt.datetime.fromisoformat(s_ + "+00:00"))
            fk.calls.clear()
            fk.asked_at = at_ // XT.NS
            r_ = sync_candles("1minute", stretches_, arch=arch2, fetch=fk, now_t=at_, now_s=at_ // XT.NS)
            return [c[3:] for c in fk.calls if c[0] == "candles"], r_["kept"]
        week = [(day_(-RECHECK_RECENT + 1), day_(0))]                         # the newest sessions as one ask, the first due to the last
        told_r = [(s_, pass_at(s_), want) for s_, want in (
            ("2025-03-07T21:31", ([(day_(-4), day_(0)), (day_(-20), day_(-5))], 2)),   # Friday 16:31: never asked - a month an ask, the newest first
            ("2025-03-07T21:35", ([], 0)),
            ("2025-03-08T04:59", ([], 0)),                                    # 23:59: seven hours on, nothing is due
            ("2025-03-08T05:20", ([(day_(0), day_(0))], 0)),                  # Saturday 00:20: Friday's trading day has ended and reached the feed - that session alone
            ("2025-03-08T05:21", ([], 0)),                                    # an equal answer (a confirmation) is an answer: not asked again
            ("2025-03-08T07:59", ([], 0)),                                    # 02:59
            ("2025-03-08T08:00", (week, 0)),                                  # 03:00: the night's revisions are there
            ("2025-03-08T08:05", ([], 0)),
            ("2025-03-09T06:59", ([], 0)),                                    # Sunday 01:59: a minute before the clock goes to 03:00
            ("2025-03-09T07:00", (week, 0)),                                  # a date with no trading day before it: once
            ("2025-03-09T08:01", ([], 0)),
            ("2025-03-10T06:59", ([], 0)),                                    # Monday 02:59
            ("2025-03-10T07:01", (week, 0)),
            ("2025-03-10T20:31", ([(day_(1), day_(1))], 1)),                  # Monday 16:31: its session, never asked
            ("2025-03-11T04:16", ([(day_(1), day_(1))], 0)),                  # Tuesday 00:16
            ("2025-03-11T07:00", ([(day_(-RECHECK_RECENT + 2), day_(1))], 0)),
            ("2025-03-14T16:00", ([(day_(2), day_(4)), (day_(-RECHECK_RECENT + 5), day_(1))], 1)),   # off for three dates, Friday at noon: the sessions never asked, and the held ones once
            ("2025-03-14T16:05", ([], 0)))]
        if [x for x in told_r if x[1] != x[2]]:
            fails.append(f"HELD PRICES ARE CHECKED AGAIN ONCE A DATE, WHEN A CHANGE IS KNOWN TO BE THERE: (at, asked, expected) {[x for x in told_r if x[1] != x[2]]}")
        edge = []
        for nm_, at_ in (("BEF", "2025-03-08T07:59"), ("AFT", "2025-03-08T08:01")):   # asked at 02:59, and at 03:01
            one_ = [(nm_, day_(-3), day_(0))]
            pass_at(at_, one_)
            edge.append([len(pass_at(s_, one_)[0]) for s_ in ("2025-03-08T08:02", "2025-03-09T06:59", "2025-03-09T07:00", "2025-03-09T07:01")])
        if edge != [[1, 0, 1, 0], [0, 0, 1, 0]]:
            fails.append(f"asked at 02:59 a session is due at 03:00, asked at 03:01 not before the next date's: {edge}")
        fk.bump_candles = 1.0                                                 # Polygon revises: the same sessions answer differently
        revised_r = pass_at("2025-03-15T07:00")
        if revised_r != ([(day_(5), day_(5)), (day_(5 - RECHECK_RECENT + 1), day_(4))], 2) or arc.read("1minute", "RCN", day_(4), day_(4), arch2)[0]["c"] != 11.0:
            fails.append(f"a revised answer was not kept as a frame and read: {revised_r}")
        fk.bump_candles = 0.0
        fk.asked_at = None
        mk_old = candle_work("1day", [(pf.MARKET, S[0], S[-1])], arch, now_s=t_now + 31 * 86400, kinds=("old",))
        if mk_old != [(pf.MARKET, d, d) for d in S] or candle_work("1day", [(pf.MARKET, S[0], S[-1])], arch, kinds=("old",)):
            fails.append(f"the whole market's older sessions 31 days on: {mk_old[:3]}")
        # THE LIST READ FROM THE PACKS' ARRAYS IS THE LIST A WALK DAY BY DAY GIVES: every kind, months half held, a day inside a month never asked, the market by its session
        def walked(size_, stretches_, arch_, now_t_, now_s_, cal_):
            due_ = dict(zip(cal_.dates, (arc.due_again(now_t_, cal_) / XT.NS).tolist()))
            newest = [d for d in cal_.dates if arc.settled_at(d, cal_) <= now_t_][-RECHECK_RECENT:]
            miss_, rec_, old_ = [], [], []
            for sc, a, b in stretches_:
                held_, last_ = arc.held(size_, sc, arch_, cal_), arc.asked(size_, sc, arch_, cal_)
                m_, r_, by_ = {}, [], {}
                for d in [d for d in cal_.dates if max(a, START) <= d and (b is None or d <= b) and arc.settled_at(d, cal_) <= now_t_]:
                    u = d if sc == pf.MARKET else d[:7]
                    if d not in held_:
                        m_.setdefault(u, []).append(d)
                    elif d in newest and last_[d] < due_[d]:
                        r_.append(d)
                    else:
                        by_.setdefault(u, []).append(d)
                miss_ += [(sc, v[0], v[-1]) for v in m_.values()]
                if r_:
                    rec_ += [(sc, d, d) for d in r_] if sc == pf.MARKET else [(sc, r_[0], r_[-1])]
                old_ += [(min(last_.get(d, 0) for d in v), (sc, v[0], v[-1])) for u, v in by_.items() if u not in m_ and now_s_ - min(last_.get(d, 0) for d in v) > RECHECK_DAYS * 86400]
            return {"missing": sorted(miss_, key=lambda w: (w[1][:7], w[0]), reverse=True), "recent": rec_, "old": [w for _s, w in sorted(old_, key=lambda x: x[0])]}
        calw, arch4 = XT.Calendar.xnys(), root / "walked"
        kw = calw.index("2025-06-20")
        W = calw.dates[kw - 70:kw + 1]
        nw_t = XT.et(W[-1], "19:30")                                   # the evening of the newest session: what was asked since 03:00 is not due
        nw_s = nw_t // XT.NS
        z_name, z_market = "1minute", "1day"

        def kept_w(sc, x, y, ago, size_=None):
            arc.add({"size": size_ or z_name, "scope": sc, "url": "u", "asked": {"from": W[x], "to": W[y]}, "asked_at": nw_s - ago, "got_at": nw_s - ago, "pages": [b'{"results": []}']}, arch4, calw)
        kept_w("FRESH", 0, 70, 60)                                     # nothing to ask
        kept_w("DUE", 0, 69, 17 * 3600)                                # the newest sessions alone, last asked at 02:30; the last by another ask since
        kept_w("DUE", 70, 70, 2 * 3600)
        kept_w("HALF", 0, 30, 5 * 86400)                               # a month half held, the later ones missing
        kept_w("AGED", 0, 24, 45 * 86400)                              # months last asked long ago, one of their days again since
        kept_w("AGED", 10, 12, 60)
        kept_w("AGED", 25, 70, 60)
        kept_w("GAP", 0, 20, 45 * 86400)                               # days inside a stretch never asked
        kept_w("GAP", 23, 70, 2 * 3600)                                # its newest asked two hours ago: not due
        kept_w("OLDER", 0, 24, 50 * 86400)
        for x in range(71):
            if x != 66:
                kept_w(pf.MARKET, x, x, 45 * 86400 if x < 25 else 2 * 3600, z_market)
        some_w = [("FRESH", W[0], None), ("DUE", W[3], None), ("HALF", W[0], W[60]), ("AGED", W[0], None), ("AGED", W[2], W[8]), ("GAP", W[0], None), ("OLDER", "2017-01-03", W[24]), ("NONE", W[40], None), ("LATER", calw.dates[kw + 3], None)]
        want_w = walked(z_name, some_w, arch4, nw_t, nw_s, calw)
        got_w = {k: candle_work(z_name, some_w, arch4, nw_t, calw, nw_s, kinds=(k,)) for k in want_w}
        if got_w != want_w or not all(want_w.values()) or candle_work(z_name, some_w[:1], arch4, nw_t, calw, nw_s):
            fails.append(f"the list read from the arrays is not the walk's: {[(k, got_w[k][:4], want_w[k][:4]) for k in want_w if got_w[k] != want_w[k] or not want_w[k]]}")
        # ...and the whole market's, of the kinds it is asked: its sessions asked over RECHECK_DAYS ago, one an ask, the longest unasked first - by hand,
        # whatever the hour; its newest are its re-settle's (_sync's step 3), so none is ever among them
        mk_w, aged_w = [(pf.MARKET, W[0], None)], [(pf.MARKET, d, d) for d in W[:25]]
        since_w = [(pf.MARKET, d, d) for d in W[25:] if d != W[66]]
        for at_w, old_w in ((nw_t, aged_w), (XT.et("2025-06-21", "00:20"), aged_w), (XT.et("2025-06-21", "03:05"), aged_w), (XT.et("2025-06-21", "07:30"), aged_w), (XT.et("2025-08-06", "12:00"), aged_w + since_w)):
            got_m = [candle_work(z_market, mk_w, arch4, at_w, calw, at_w // XT.NS, kinds=(k,)) for k in ("old", "missing")]
            if got_m != [old_w, walked(z_market, mk_w, arch4, at_w, at_w // XT.NS, calw)["missing"]] or (pf.MARKET, W[66], W[66]) not in got_m[1]:
                fails.append(f"the whole market's list at {XT.wall(at_w)}: old {got_m[0][:4]} ({len(got_m[0])}, expected {len(old_w)}), missing {got_m[1][:4]}")
        many = [("M%02d" % k, S[0], S[-1]) for k in range(40)]
        rep = sync_candles("1minute", many, arch=arch2, fetch=fk, budget=0)
        if rep["asked"] != CANDLE_PARALLEL or rep["left"] != 40 - CANDLE_PARALLEL or not rep["budget_spent"] or len(candle_work("1minute", many, arch2)) != 40 - CANDLE_PARALLEL:
            fails.append(f"a spent budget: asked {rep['asked']}, left {rep['left']}")
        # A LIVING SECURITY'S SESSIONS WITHOUT A TRADE ARE ASKED TOO (2026-11-10: ROKU and TCBI traded nothing on Monday; their stretches ended at
        # their last candle, so Monday was never asked, never seen, and held the universes' hour candles): an open stretch is asked through the
        # newest session whose data has ended - a session it traded nothing in answered empty, held settled, never asked again as missing
        arch3 = td / "candles_archive_open"
        end_t = arc.settled_at(S[-1], calx) + 1                       # a moment just after the newest session's data ended
        fk.quiet = {("OPN", S[-1])}
        open_work = candle_work("1minute", [("OPN", S[-3], None)], arch3, now_t=end_t)
        shut_work = candle_work("1minute", [("OPN", S[-3], S[-2])], arch3, now_t=end_t)
        sync_candles("1minute", [("OPN", S[-3], None)], arch=arch3, fetch=fk, now_t=end_t)
        left_work = candle_work("1minute", [("OPN", S[-3], None)], arch3, now_t=end_t, kinds=("missing",))
        fk.quiet = set()
        if open_work != [("OPN", S[-3], S[-1])] or shut_work != [("OPN", S[-3], S[-2])] or S[-1] not in arc.held("1minute", "OPN", arch3, calx) or left_work:
            fails.append(f"A LIVING SECURITY'S SESSIONS WITHOUT A TRADE ARE ASKED TOO: an open stretch asked {open_work} (a closed one {shut_work}); the untraded session held "
                         f"{S[-1] in arc.held('1minute', 'OPN', arch3, calx)}; asked again as missing {left_work}")

        # ---- THE FACTS (the reference store under the same contract) — a fresh root, sessions first
        td2 = Path(scratch.folder(prefix="orchard-ingest-facts-"))   # its OWN local root: rigs a-j already filled td's reference store
        root2 = td2 / "days"
        ref2 = places(root2)[2]                                       # sync() derives it from the root: <local>/days <-> <local>/cache/reference2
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
        rc = reference.record("CCC", ref2)
        ra = reference.record("DDD-E", ref2)
        if not (rc["active"] is False and rc["weighted_shares"] is None and rc["name"] == "C Corp (delisted)"):
            fails.append(f"a delisted name's record is not an honest unknown: {rc}")
        if not (ra["weighted_shares"] == 4e6 and ra["type"] == "CS" and ra["cik"] == "0000000004" and ra["active"] is True):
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
        landed = sorted(fact_ticker(f.name) for f in ref2.glob("*.json") if not f.name.startswith("_"))   # the folder's index is bookkeeping, not a record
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
        if asked != ["AAA", "CCC"] or rep["facts"]["stale"] != 2:
            fails.append(f"staleness pass asked for {asked} (stale {rep['facts']['stale']}), expected AAA and CCC, each last checked long ago, delisted or not: a ticker not live today can be a new listing's tomorrow (BBB fresh)")
        said_bbb = fact_file(ref2, "BBB").read_text()
        fact_file(ref2, "BBB").unlink()
        reference.keep(ref2, "BBB", reference.statement({}, False, reference.moment_of(n0)), n0)
        _fsm.flush_checked(ref2)
        fk.calls.clear()
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=6 * UNPOSTED_COOLDOWN), target=tgt)
        if "BBB" not in [c[1] for c in fk.calls if c[0] == "ref"]:
            fails.append("AN EMPTY ANSWER IS NOT A FACT: a name that states nothing, checked a moment ago, is asked again at the next pass while it trades")
        fact_file(ref2, "BBB").unlink()                              # BBB an empty answer again (the pass before asked it, and the source named it): the case this check is about
        reference.keep(ref2, "BBB", reference.statement({}, False, reference.moment_of(n0)), n0)
        _fsm.flush_checked(ref2)
        last_of = cstore.read_ints
        cstore.read_ints = lambda size, scope, root_=None: last_of(size, scope, root_)[:-1]                       # BBB with no candle in the store's newest session
        fk.calls.clear()
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=6 * UNPOSTED_COOLDOWN), target=tgt)
        cstore.read_ints = last_of
        if "BBB" in [c[1] for c in fk.calls if c[0] == "ref"]:
            fails.append("...and one that has stopped trading waits for the cadence: the source will not name it at the next pass")
        fact_file(ref2, "BBB").write_text(said_bbb)
        # (f4b) A LISTING THAT STOPPED TRADING IS ASKED AGAIN (2026-11-10: five names delisted 11-03 were asked 11-04 while the detail still answered,
        #       then waited 30 days, their lives open): a live listing the market's whole reply of the newest session does not list, checked before
        #       that reply was asked, is asked at the next pass; checked after it, it waits for the next session's reply
        replies_ = arc.market_replies(places(root2)[0])
        reply_s = max(replies_.items())[1]                                # when the newest session's whole reply was asked
        before_, after_ = dt.datetime.fromtimestamp(reply_s - 3600), dt.datetime.fromtimestamp(reply_s + 3600)
        live_aaa = reference.listed(reference.record("AAA", ref2))
        listed_ = arc.market_entries
        arc.market_entries = lambda session, root_=None, cal_=None: listed_(session, root_, cal_) - {"AAA"}   # AAA traded nothing in the newest session
        try:
            _fsm.note_checked(ref2, "AAA", before_)
            _fsm.flush_checked(ref2)
            fk.calls.clear()
            sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=7 * UNPOSTED_COOLDOWN), target=tgt)
            asked_once = "AAA" in [c[1] for c in fk.calls if c[0] == "ref"]
            _fsm.note_checked(ref2, "AAA", after_)
            _fsm.flush_checked(ref2)
            fk.calls.clear()
            sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=8 * UNPOSTED_COOLDOWN), target=tgt)
            asked_again = "AAA" in [c[1] for c in fk.calls if c[0] == "ref"]
        finally:
            arc.market_entries = listed_
        if not (live_aaa and asked_once and not asked_again):
            fails.append("A LISTING THAT STOPPED TRADING IS ASKED AGAIN: a live listing the newest session's whole reply does not list, checked before that reply, is asked at the next pass "
                         "(live %s, asked %s); checked after it, it waits (asked again %s)" % (live_aaa, asked_once, asked_again))
        # (f5) the shape: the file keeps statements (each its moments, the detail endpoint's answer and exactly the one-source facts - no
        #      mcap, no sic_desc); the record derived from them is those facts and whether the listing is live
        st_ = json.loads(fact_file(ref2, "AAA").read_text())["said"][-1]
        if set(st_) != {"at", "asked", "detail", "facts"} or set(st_["facts"]) != {"name", "type", "weighted_shares", "class_shares", "cik", "sic", "exchange"} \
                or set(reference.record("AAA", ref2)) != {"name", "type", "weighted_shares", "class_shares", "cik", "sic", "exchange", "active"}:
            fails.append(f"reference statement / record fields: {st_} {reference.record('AAA', ref2)}")
        # (f6) A SHARE COUNT IS A FACT ON A DATE (2026-10-19): a re-check whose reply no longer states the counts keeps them (the blank
        #      kept as said); a re-check that says the same leaves the file untouched
        _fsm.note_checked(ref2, "AAA", n0 - dt.timedelta(days=FACTS_REFRESH_DAYS + 10)); _fsm.flush_checked(ref2)
        fk.blank = {"AAA"}; fk.calls.clear()
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=6 * UNPOSTED_COOLDOWN), target=tgt)
        r6 = reference.record("AAA", ref2); said6 = json.loads(fact_file(ref2, "AAA").read_text())["said"]
        m6 = fact_file(ref2, "AAA").stat().st_mtime
        _fsm.note_checked(ref2, "AAA", n0 - dt.timedelta(days=FACTS_REFRESH_DAYS + 10)); _fsm.flush_checked(ref2)
        fk.calls.clear()
        import time as _tm
        _tm.sleep(0.05)
        sync(root=root2, fetch=fk, now=n0 + dt.timedelta(seconds=7 * UNPOSTED_COOLDOWN), target=tgt)
        if not ([c for c in fk.calls if c[0] == "ref"] == [("ref", "AAA")] and r6["weighted_shares"] == 1e6 and r6["class_shares"] == 1e6
                and said6[-1]["facts"]["weighted_shares"] is None and fact_file(ref2, "AAA").stat().st_mtime == m6):
            fails.append(f"a reply without the counts: record {r6}, statements {said6}, re-asked {fk.calls}, the file moved on the same reply {fact_file(ref2, 'AAA').stat().st_mtime != m6}")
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
