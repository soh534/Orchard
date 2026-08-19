"""Earnings-announcement dates + times from EDGAR (free, exact).

The 8-K with item 2.02 ("Results of Operations and Financial Condition") is filed when
a company reports earnings. We capture the filing date AND the SEC acceptanceDateTime
(genuine UTC) per event, cache to the local cache, and let build_dataset turn
each into a fractional "reaction" position: the release happens OUTSIDE trading hours
(before the open or after the close), so it belongs in the GAP between two candles, just
before the first session that opens on the news. acceptanceDateTime -> ET tells us which
gap (after-close => next session; before-open => that session).

CIK map = current S&P members (data/sp500_members.csv); delisted names aren't in it.
SEC rules: identifying User-Agent, <10 req/s.
"""

import json
import time
import urllib.request
from pathlib import Path

import pandas as pd

from paths import EARN

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Orchard Research owner2@example.invalid"}
START = "2018-01-01"


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()


def cik_map():
    """{normalized-symbol: cik} for current S&P members (dots -> dashes to match the price universe)."""
    m = pd.read_csv(ROOT / "data" / "sp500_members.csv")
    return {str(s).replace(".", "-").strip(): int(c) for s, c in zip(m["Symbol"], m["CIK"]) if pd.notna(c)}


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
                head = _strip(_get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{c['accn']}/{name}").decode("utf-8", "ignore"))[:3000]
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
            d = json.loads(_get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/{tax}/{con}.json"))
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
    p = EARN / f"{ticker}.json"
    if not p.exists():
        return False
    try:
        o = json.loads(p.read_text())
        if not (isinstance(o, dict) and "events" in o):     # old date-list format -> refetch
            return False
        newest = max((e["d"] for e in o.get("events", []) if e.get("d")), default=None)
        if newest is not None:
            import datetime as _d2
            age = (_d2.date.today() - _d2.date.fromisoformat(newest)).days
            if age > 80 and time.time() - p.stat().st_mtime > 86400:
                return False
        return True
    except Exception:
        return False


def fetch(ticker, cik):
    """Earnings 8-K events (>= START) for one ticker: {"events": [{d, acc}, ...]}, cached to EARN/{ticker}.json."""
    events, accmap, all8k = [], {}, []
    sub = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    _collect(sub["filings"]["recent"], events); _accmap(sub["filings"]["recent"], accmap); _collect8k(sub["filings"]["recent"], all8k)
    recent_dates = sub["filings"]["recent"].get("filingDate", [])
    oldest = min(recent_dates) if recent_dates else "9999"
    if oldest > START:                                       # recent block didn't reach back far enough -> pull older archives
        for ff in sub["filings"].get("files", []):
            if ff.get("filingTo", "") >= START:
                time.sleep(0.12)
                blk = json.loads(_get(f"https://data.sec.gov/submissions/{ff['name']}"))
                _collect(blk, events); _accmap(blk, accmap); _collect8k(blk, all8k)
    if not events:                                           # no 8-K item 2.02 -> foreign private issuer; recover dates from the XBRL revenue filings (6-K / 20-F)
        _collect_xbrl(cik, accmap, events)
    elif all8k:                                              # quarterly reporter: fill mis-coded-item holes in the 2.02 cadence (GEV 2Q25)
        events += _recover_gaps(cik, all8k, sorted((e for e in events if e["d"] >= START), key=lambda e: e["d"]))
    seen, uniq = set(), []                                   # dedup by filing date, keep >= START, oldest first
    for ev in sorted(events, key=lambda e: e["d"]):
        if ev["d"] >= START and ev["d"] not in seen:
            seen.add(ev["d"]); uniq.append(ev)
    out = {"events": uniq}
    (EARN / f"{ticker}.json").write_text(json.dumps(out))
    return out


def main():
    """Sweep the universe; refetch only names whose cache is DUE (see _is_current). Returns the
    number actually refetched, so serve.py's hourly sweep knows whether the dataset needs a rebuild (a refetch moves the EARN cache past it)."""
    cm = cik_map()
    done, err, fetched = 0, 0, 0
    for n, (t, cik) in enumerate(sorted(cm.items()), 1):
        if _is_current(t):
            done += 1
            continue
        try:
            fetch(t, cik)
            done += 1; fetched += 1
            time.sleep(0.12)                                 # stay well under SEC's 10 req/s
        except Exception as e:
            err += 1
            print(f"  {t} (CIK {cik}) failed: {e}")
        if n % 100 == 0:
            print(f"  {n}/{len(cm)} ...", flush=True)
    print(f"done: {done}/{len(cm)} tickers cached to {EARN} ({fetched} refetched, {err} errors)")
    return fetched


if __name__ == "__main__":
    main()
