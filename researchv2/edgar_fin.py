"""Quarterly fundamentals (diluted EPS, net income, revenue) straight from EDGAR XBRL.

WHY: Polygon's financials product LAGS filings by weeks-to-months for some names (the GOOG
incident: Q1 was announced Apr 30, the 10-Q was on EDGAR days later, Polygon still lacked it
in July) and skips foreign 6-K filers entirely (ARM: empty). EDGAR is the ORIGIN — the numbers
appear the day the filing lands. serve.py merges these quarters into the FIN cache wherever
Polygon is missing a period, so the app shows real filed numbers as soon as they exist.

Method: companyfacts per CIK. For each metric, prefer facts spanning ONE fiscal quarter
(~13 weeks); where an issuer only tags year-to-date spans (ARM's 6-Ks), difference consecutive
YTD values that share a fiscal-year start (exact for net income / revenue, the standard
approximation for EPS). Per period, the EARLIEST-filed value wins — as announced, immune to
later restatements rewriting history.

SEC etiquette: identifying User-Agent, <10 req/s.
"""

import json
import urllib.request

UA = {"User-Agent": "Orchard Research owner2@example.invalid"}

_CONCEPTS = {   # metric -> taxonomy/tag candidates, first hit wins per fact-period (issuers split across these)
    "eps": [("us-gaap", "EarningsPerShareDiluted"), ("us-gaap", "EarningsPerShareBasicAndDiluted"),
            ("ifrs-full", "DilutedEarningsLossPerShare"), ("ifrs-full", "BasicAndDilutedEarningsLossPerShare")],
    "ni":  [("us-gaap", "NetIncomeLoss"), ("ifrs-full", "ProfitLoss")],
    "rev": [("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"), ("us-gaap", "Revenues"),
            ("us-gaap", "SalesRevenueNet"), ("ifrs-full", "Revenue"), ("ifrs-full", "RevenueFromContractsWithCustomers")],
}

_CIKS = None


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()


def cik_for(ticker):
    """CIK from SEC's full ticker map (covers every US listing incl. foreign issuers; module-cached)."""
    global _CIKS
    if _CIKS is None:
        rows = json.loads(_get("https://www.sec.gov/files/company_tickers.json")).values()
        _CIKS = {r["ticker"].upper().replace(".", "-"): r["cik_str"] for r in rows}
    return _CIKS.get(ticker.upper().replace(".", "-"))


def _days(a, b):
    import datetime as dt
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def _facts_for(fx, metric):
    """{(start, end): value} for one metric. Tags are tried in priority order and each PERIOD takes its
    value from the first tag that covers it (issuers switch tags across years — GOOG's revenue moved
    between Revenues and RevenueFromContract...; stopping at the first tag with any data lost the other
    years' quarters). One value per period = no double counting; earliest-FILED wins within a tag (as
    announced, immune to restatements)."""
    out = {}
    for tax, tag in _CONCEPTS[metric]:
        node = (fx.get(tax) or {}).get(tag)
        if not node:
            continue
        best = {}
        for facts in (node.get("units") or {}).values():
            for f in facts:
                s, e, v, fd = f.get("start"), f.get("end"), f.get("val"), f.get("filed")
                if not (s and e and v is not None and fd):
                    continue
                k = (s, e)
                if k not in best or fd < best[k][1]:
                    best[k] = (v, fd)
        for k, (v, _fd) in best.items():
            if k not in out:
                out[k] = v
    return out


def _quarterly(facts):
    """{quarter_end: value} from period facts: direct ~13-week spans, plus differencing of
    consecutive YTD spans sharing a fiscal-year start (fills Q2-Q4 for YTD-only taggers)."""
    out = {}
    for (s, e), v in facts.items():
        if 80 <= _days(s, e) <= 100:                  # a single fiscal quarter, tagged directly
            out[e] = v
    ytd = {}                                          # fiscal-year start -> [(end, value)]
    for (s, e), v in facts.items():
        if _days(s, e) > 100:
            ytd.setdefault(s, []).append((e, v))
    for s, rows in ytd.items():
        rows.sort()
        prev_end, prev_val = None, None
        for e, v in rows:
            if prev_end is None:
                pass                                  # the first YTD span's own quarter came from the direct pass (Q1 == first YTD when durations overlap)
            elif e not in out and 80 <= _days(prev_end, e) <= 100:
                out[e] = v - prev_val                 # Q(n) = YTD(n) − YTD(n−1): exact for NI/revenue, standard approximation for EPS
            prev_end, prev_val = e, v
    return out


def fetch_one(ticker):
    """{"q": [{end, eps, ni, rev}, ...]} newest-first — same shape as polygon_eps.fetch_one."""
    cik = cik_for(ticker)
    if cik is None:
        return {"q": []}
    fx = json.loads(_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")).get("facts") or {}
    per = {m: _quarterly(_facts_for(fx, m)) for m in _CONCEPTS}
    ends = sorted(set(per["eps"]) | set(per["ni"]) | set(per["rev"]), reverse=True)[:12]
    return {"q": [{"end": e, "eps": per["eps"].get(e), "ni": per["ni"].get(e), "rev": per["rev"].get(e)} for e in ends]}


if __name__ == "__main__":
    import sys
    for t in (sys.argv[1:] or ["GOOG", "ARM", "AAPL"]):
        q = fetch_one(t)["q"]
        print(f"\n{t}: {len(q)} quarters")
        for r in q[:6]:
            ni = f"{r['ni'] / 1e9:8.2f}B" if r["ni"] is not None else "       —"
            rv = f"{r['rev'] / 1e9:8.2f}B" if r["rev"] is not None else "       —"
            print(f"  {r['end']}  eps {r['eps'] if r['eps'] is not None else '—':>6}  ni {ni}  rev {rv}")
