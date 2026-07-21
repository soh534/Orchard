"""Earnings-announcement dates + times from EDGAR (free, exact).

The 8-K with item 2.02 ("Results of Operations and Financial Condition") is filed when
a company reports earnings. We capture the filing date AND the SEC acceptanceDateTime
(genuine UTC) per event, cache to the shared cache, and let polygon_build turn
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
    p = EARN / f"{ticker}.json"
    if not p.exists():
        return False
    try:
        o = json.loads(p.read_text())
        return isinstance(o, dict) and "events" in o        # new format (dict with events), not the old date-list
    except Exception:
        return False


def fetch(ticker, cik):
    """Earnings 8-K events (>= START) for one ticker: {"events": [{d, acc}, ...]}, cached to EARN/{ticker}.json."""
    events, accmap = [], {}
    sub = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    _collect(sub["filings"]["recent"], events); _accmap(sub["filings"]["recent"], accmap)
    recent_dates = sub["filings"]["recent"].get("filingDate", [])
    oldest = min(recent_dates) if recent_dates else "9999"
    if oldest > START:                                       # recent block didn't reach back far enough -> pull older archives
        for ff in sub["filings"].get("files", []):
            if ff.get("filingTo", "") >= START:
                time.sleep(0.12)
                blk = json.loads(_get(f"https://data.sec.gov/submissions/{ff['name']}"))
                _collect(blk, events); _accmap(blk, accmap)
    if not events:                                           # no 8-K item 2.02 -> foreign private issuer; recover dates from the XBRL revenue filings (6-K / 20-F)
        _collect_xbrl(cik, accmap, events)
    seen, uniq = set(), []                                   # dedup by filing date, keep >= START, oldest first
    for ev in sorted(events, key=lambda e: e["d"]):
        if ev["d"] >= START and ev["d"] not in seen:
            seen.add(ev["d"]); uniq.append(ev)
    out = {"events": uniq}
    (EARN / f"{ticker}.json").write_text(json.dumps(out))
    return out


def main():
    cm = cik_map()
    done, err = 0, 0
    for n, (t, cik) in enumerate(sorted(cm.items()), 1):
        if _is_current(t):
            done += 1
            continue
        try:
            fetch(t, cik)
            done += 1
            time.sleep(0.12)                                 # stay well under SEC's 10 req/s
        except Exception as e:
            err += 1
            print(f"  {t} (CIK {cik}) failed: {e}")
        if n % 100 == 0:
            print(f"  {n}/{len(cm)} ...", flush=True)
    print(f"done: {done}/{len(cm)} tickers cached to {EARN} ({err} errors)")


if __name__ == "__main__":
    main()
