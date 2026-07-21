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
    "ni":  [("us-gaap", "NetIncomeLoss"), ("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic"),
            ("us-gaap", "ProfitLoss"), ("ifrs-full", "ProfitLoss")],   # fallbacks: issuers drift tags (BE's recent quarters carry no clean NetIncomeLoss spans)
    "nix": [("us-gaap", "NetIncomeLossAvailableToCommonStockholdersDiluted"),          # VALIDATION-ONLY numerator for the EPS cross-check — closest to the EPS definition
            ("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic"),
            ("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss"), ("ifrs-full", "ProfitLoss")],
    "rev": [("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"), ("us-gaap", "Revenues"),
            ("us-gaap", "SalesRevenueNet"), ("ifrs-full", "Revenue"), ("ifrs-full", "RevenueFromContractsWithCustomers")],
    "sh":  [("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),            # diluted share count — used ONLY to VALIDATE eps facts, never emitted
            ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic"),
            ("ifrs-full", "WeightedAverageShares"), ("ifrs-full", "AdjustedWeightedAverageShares")],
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


def _sanitize_eps(ticker, eps_facts, ni_facts, sh_facts):
    """Validate every EPS SPAN-fact before any quarterly derivation — filer-entered XBRL
    scale errors are a known EDGAR defect and one bad YTD fact poisons TWO quarters via
    differencing (the BE 2025-10-28 10-Q tagged Q3 as -100 and YTD as -380 for a real
    -0.10/-0.38; the derived Q4 then read +379.63). The cross-check is pure filed
    arithmetic: implied = NI / diluted shares for the SAME span.
      - off by ~10/100/1000x -> a decimals-attribute error: REPAIR by dividing (decoding
        the filer's intended value; BE -100 -> -0.10, matching the human-readable filing)
      - inconsistent any other way (>5x), or |eps| absurd with no cross-check -> DROP
        (honest gap over plausible-wrong; the no-estimates doctrine)
    Every repair/drop prints — artifacts must be LOUD, never silent."""
    out = {}
    for k, v in eps_facts.items():
        ni, sh = ni_facts.get(k), sh_facts.get(k)
        # The cross-check has THREE unknowns — eps, ni, or the SHARE COUNT can each be mis-scaled
        # (old XRAY/BCRX filings tag shares in THOUSANDS; trusting that denominator "repaired" a
        # correct 0.96 into 960 on 2026-07-21). The decider: only cross-check when the shares fact
        # itself is a plausible outstanding count; a repair must also land in EPS-plausible range.
        implied = (ni / sh) if (ni is not None and sh and 1e6 <= abs(sh) <= 5e10) else None
        if implied is not None and abs(implied) > 0.01 and v:
            ratio = abs(v / implied)
            if ratio >= 5 or ratio <= 0.2:
                fixed = None
                for p in (10, 100, 1000, 10000):     # decimals-scale error: tagged value is implied x 10^n (or /10^n)
                    if 0.75 <= ratio / p <= 1.33:
                        fixed = v / p
                    elif 0.75 <= (1 / ratio) / p <= 1.33:
                        fixed = v * p
                if fixed is not None and abs(fixed) <= 400:
                    print(f"  !! {ticker} {k[0]}..{k[1]}: EPS fact {v} is a ~{ratio:.0f}x scale error vs NI/shares "
                          f"{implied:.2f} — repaired to {fixed:.2f}")
                    out[k] = round(fixed, 4)
                else:
                    print(f"  !! {ticker} {k[0]}..{k[1]}: EPS fact {v} inconsistent with NI/shares {implied:.2f} — DROPPED")
                continue
        elif implied is None and v is not None and abs(v) > 400:   # no cross-check possible: generous absolute bound (BKNG FY ~ $200)
            print(f"  !! {ticker} {k[0]}..{k[1]}: EPS fact {v} beyond plausibility with no NI/shares cross-check — DROPPED")
            continue
        out[k] = v
    return out


def fetch_one(ticker):
    """{"q": [{end, eps, ni, rev}, ...]} newest-first — same shape as polygon_eps.fetch_one."""
    cik = cik_for(ticker)
    if cik is None:
        return {"q": []}
    fx = json.loads(_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")).get("facts") or {}
    span = {m: _facts_for(fx, m) for m in _CONCEPTS}
    span["eps"] = _sanitize_eps(ticker, span["eps"], span["nix"], span["sh"])   # nix = EPS-definition numerator (validation only)
    per = {m: _quarterly(span[m]) for m in ("eps", "ni", "rev")}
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
