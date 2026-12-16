"""Earnings-announcement dates + times from EDGAR (free, exact).

The 8-K with item 2.02 ("Results of Operations and Financial Condition") is filed when
a company reports earnings. We capture the filing date AND the SEC acceptanceDateTime
(genuine UTC) per event, cache to the local cache, and let build_dataset turn
each into a fractional "reaction" position: the release happens OUTSIDE trading hours
(before the open or after the close), so it belongs in the GAP between two candles, just
before the first session that opens on the news. acceptanceDateTime -> ET tells us which
gap (after-close => next session; before-open => that session).

CIK = the reference record's (Polygon, `ref/` — ONE road for the filer id; the CSV's CIK column and the SEC ticker
map are not read). The universe swept is the ingest's fact universe (S&P point-in-time members + the watchlist
names); the ingest calls sweep() on every pass — due-driven, so steady state is a handful of fetches a day.
SEC rules: identifying User-Agent, <10 req/s.
"""

import sec                                     # THE SEC CLIENT (library/sec.py, 2026-10-03)
import fileio
import json
import os
import time
import urllib.request
from pathlib import Path

import factstore as fs
from paths import EARN, fact_file
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent
START = "2018-01-01"


def cik_of(ticker):
    """The SEC filer id of a name from ITS REFERENCE RECORD (reference.record, Polygon) — the one road; None when the store has no
    statement for it or Polygon never stated a CIK (a fund, a foreign listing without SEC filings, an unknown symbol)."""
    import reference
    r = reference.record(ticker)
    c = r["cik"] if r else None
    return int(c) if c else None


def latest_announcement(tk):
    """Newest earnings-announcement date from the EARN store ('' when unknown)."""
    try:
        return max((e.get("d") or "" for e in fileio.read_json(fact_file(EARN, tk)).get("events", [])), default="")
    except Exception:
        return ""


def _collect(rec, out):
    """Append {d: filingDate, acc: acceptanceDateTime(UTC)} for every 8-K carrying item 2.02."""
    forms, dates = rec.get("form", []), rec.get("filingDate", [])
    items, accs = rec.get("items", []), rec.get("acceptanceDateTime", [])
    for i in range(len(forms)):
        if forms[i] == "8-K" and i < len(items) and "2.02" in (items[i] or ""):
            out.append({"d": dates[i], "acc": accs[i] if i < len(accs) else None})


def _collect8k(rec, out):
    """Every NON-2.02 8-K (date, acceptance, bare accession) — the candidate pool for gap recovery."""
    forms, dates = rec.get("form", []), rec.get("filingDate", [])
    items, accs, nums = rec.get("items", []), rec.get("acceptanceDateTime", []), rec.get("accessionNumber", [])
    for i in range(len(forms)):
        if forms[i] == "8-K" and "2.02" not in ((items[i] if i < len(items) else "") or ""):
            out.append({"d": dates[i], "acc": accs[i] if i < len(accs) else None,
                        "accn": (nums[i] if i < len(nums) else "").replace("-", "")})


def _recover_gaps(cik, all8k, events):
    """Announcements hiding in MIS-CODED 8-Ks (the GEV 2Q25 trap: results + an acquisition closing rode
    one item-2.01 filing, so the strict 2.02 filter silently lost the quarter — no marker, no reaction
    anchor). A quarterly reporter leaves a >150-day hole in its 2.02 cadence when that happens; for each
    hole (and the trailing edge), sniff the window's non-2.02 8-Ks: the one whose EX-99 exhibit TEXT
    announces quarterly results IS the missing event. Text is the discriminator — item codes and exhibit
    filenames are both per-company whim."""
    import re as _re
    import datetime as _dt
    from edgar_text import press_exhibit, _strip
    PAT = _re.compile(r"reports?\s+(?:record\s+)?(?:first|second|third|fourth)[-\s]quarter"
                      r"|quarterly\s+(?:financial\s+)?results|reports?\s+q[1-4]\b", _re.I)
    day = lambda s: _dt.date.fromisoformat(s)
    edges = [e["d"] for e in events] + [_dt.date.today().isoformat()]
    added = []
    for i in range(len(edges) - 1):
        if (day(edges[i + 1]) - day(edges[i])).days <= 150:
            continue
        for c in sorted((c for c in all8k if edges[i] < c["d"] < edges[i + 1]), key=lambda c: c["d"]):
            try:
                time.sleep(0.12)
                name = press_exhibit(cik, c["accn"])
                if not name:
                    continue
                head = _strip(sec.get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{c['accn']}/{name}").decode("utf-8", "ignore"))[:3000]
                if PAT.search(head):
                    added.append({"d": c["d"], "acc": c["acc"]})
                    break                                    # one recovery per hole
            except Exception:
                continue
    return added


_REV_CONCEPTS = [("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"), ("us-gaap", "Revenues"),
                 ("ifrs-full", "Revenue"), ("ifrs-full", "RevenueFromContractsWithCustomers")]


def _accmap(rec, m):
    """accessionNumber -> {d: filingDate, acc: acceptanceDateTime} for every filing in this block, so the
    XBRL-facts path can recover the RELEASE timing (companyconcept gives accn + date, not the acceptance time)."""
    nums, dates = rec.get("accessionNumber", []), rec.get("filingDate", [])
    accs = rec.get("acceptanceDateTime", [])
    for i in range(len(nums)):
        m[nums[i]] = {"d": dates[i], "acc": accs[i] if i < len(accs) else None}


def _collect_xbrl(cik, accmap, out):
    """Foreign private issuers (6-K / 20-F) report earnings with NO 8-K item 2.02 -- but they DO tag revenue
    in XBRL. Every 6-K/20-F that reports a fiscal period's revenue IS an earnings release; its release timing
    comes from accmap. Union across revenue concepts (issuers split between the us-gaap and ifrs-full taxonomies)."""
    seen = set()
    for tax, con in _REV_CONCEPTS:
        try:
            d = json.loads(sec.get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/{tax}/{con}.json"))
        except Exception:
            continue
        time.sleep(0.12)
        for facts in d.get("units", {}).values():
            for f in facts:
                accn = f.get("accn")
                if f.get("form") in ("6-K", "20-F") and accn and accn not in seen and accn in accmap:
                    seen.add(accn); out.append(accmap[accn])


def _is_current(ticker):
    """Cache exists in the new format AND isn't DUE for a new announcement. The GEV July-22 hole:
    'exists' was treated as 'current', so a cache built in April never learned July's 8-K — the
    marker for the year's biggest earnings reaction simply wasn't there. A quarterly reporter
    announces every ~91 days; once the newest cached event is >80 days old, a new one may exist —
    re-check EDGAR, throttled to once a day (file mtime) until it lands. Steady state: a handful
    of names come due each day, ~one fetch each."""
    p = fact_file(EARN, ticker)
    if not p.exists():
        return False
    try:
        o = fileio.read_json(p)
        if not (isinstance(o, dict) and "events" in o):     # old date-list format -> refetch
            return False
        if fs.is_absent(o):                                 # EDGAR will never serve this filer: the absence IS the answer (factstore) - never re-asked
            return True
        newest = max((e["d"] for e in o.get("events", []) if e.get("d")), default=None)
        if newest is not None:
            import datetime as _d2
            age = (_d2.date.today() - _d2.date.fromisoformat(newest)).days
            if age > 80 and fs.checked_older_than(EARN, ticker, 86400):   # throttled to once a day by the bookkeeping beside the fact (2026-09-08: the file's mtime no longer moves on an unchanged re-check)
                return False
        return True
    except Exception:
        return False


def fetch(ticker, cik):
    """Earnings 8-K events (>= START) for one ticker: {"events": [{d, acc}, ...]}, cached to EARN/{ticker}.json."""
    events, accmap, all8k = [], {}, []
    try:
        sub = json.loads(sec.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    except Exception as e:
        if fs.terminal(e):                                   # a merged / dissolved filer: EDGAR has no submissions and never will
            return fs.write_absent(EARN, ticker, "edgar-404", {"events": []})
        raise
    _collect(sub["filings"]["recent"], events); _accmap(sub["filings"]["recent"], accmap); _collect8k(sub["filings"]["recent"], all8k)
    recent_dates = sub["filings"]["recent"].get("filingDate", [])
    oldest = min(recent_dates) if recent_dates else "9999"
    if oldest > START:                                       # recent block didn't reach back far enough -> pull older archives
        for ff in sub["filings"].get("files", []):
            if ff.get("filingTo", "") >= START:
                time.sleep(0.12)
                blk = json.loads(sec.get(f"https://data.sec.gov/submissions/{ff['name']}"))
                _collect(blk, events); _accmap(blk, accmap); _collect8k(blk, all8k)
    if not events:                                           # no 8-K item 2.02 -> foreign private issuer; recover dates from the XBRL revenue filings (6-K / 20-F)
        _collect_xbrl(cik, accmap, events)
    elif all8k:                                              # quarterly reporter: fill mis-coded-item holes in the 2.02 cadence (GEV 2Q25)
        events += _recover_gaps(cik, all8k, sorted((e for e in events if e["d"] >= START), key=lambda e: e["d"]))
    seen, uniq = set(), []                                   # dedup by filing date, keep >= START, oldest first
    for ev in sorted(events, key=lambda e: e["d"]):
        if ev["d"] >= START and ev["d"] not in seen:
            seen.add(ev["d"]); uniq.append(ev)
    return fs.write(EARN, ticker, {"events": uniq})           # the contract writes it: stamped, atomic, case-safe


def sweep(tickers, progress=None, abort_after=5):
    """Make the EARN store complete for `tickers` (the ingest's fact universe) and refresh the names that are DUE
    (see _is_current): expected − current = the work; each fetch an atomic file; consecutive failures abort the pass.
    Returns {"expected", "present", "missing", "nocik", "fetched", "errors"} — the ingest folds it into the status.
    A machine that gives no contact for the filings service (sec.contact) stops the pass here, before any name: settings.Missing travels up
    to the ingest, which says it - an unknown, never a name with no filings."""
    sec.contact()
    todo = [t for t in tickers if not _is_current(t)]
    rep = {"expected": len(tickers), "fetched": 0, "absent": 0, "errors": 0, "nocik": 0, "aborted": False}
    total = len(todo)
    if progress is not None:
        progress(0, total, "earnings dates")
    consecutive = 0
    for n, t in enumerate(todo, 1):
        cik = cik_of(t)
        if cik is None:
            rep["nocik"] += 1                              # no filer id on record: nothing to ask EDGAR for (a fund, a foreign listing) — counted, not hidden
        else:
            try:
                got = fetch(t, cik)
                rep["fetched"] += 1
                if fs.is_absent(got):
                    rep["absent"] += 1                       # stored once as "EDGAR has nothing here" - NOT an error, and it must never abort the pass
                consecutive = 0
                time.sleep(0.12)                           # stay well under SEC's 10 req/s
            except Exception as e:
                rep["errors"] += 1
                consecutive += 1
                if rep["errors"] <= 3:
                    print(f"  earnings {t} (CIK {cik}) failed: {str(e)[:100]}", flush=True)
                if consecutive >= abort_after:
                    rep["aborted"] = True
                    break
        if progress is not None:
            progress(n, total, "earnings dates")
    fs.flush_checked(EARN)                                 # the pass's bookkeeping lands once, beside the facts
    present = sum(1 for t in tickers if fact_file(EARN, t).exists())
    rep.update(present=present, missing=len(tickers) - present)
    return rep


def main():
    """CLI: sweep the ingest's fact universe once."""
    import ingest
    r = sweep(ingest.fact_universe(), progress=lambda d, t, ph: print(f"  {d}/{t}", flush=True) if t and d % 50 == 0 else None)
    print(f"done: {r}")
    return r["fetched"]


if __name__ == "__main__":
    main()
