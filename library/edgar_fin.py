"""Quarterly fundamentals straight from EDGAR XBRL — THE one source: diluted EPS, net income, revenue and the
net-income anatomy (operating income, D&A, interest, tax, other) per fiscal quarter, one companyfacts fetch per name.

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

import asking
import sec                                     # THE SEC CLIENT (library/sec.py, 2026-10-03)
import fileio
import json
import urllib.request
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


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
    "oi":   [("us-gaap", "OperatingIncomeLoss"), ("ifrs-full", "ProfitLossFromOperatingActivities")],
    "intx": [("us-gaap", "InterestExpense"), ("us-gaap", "InterestIncomeExpenseNet"),
             ("us-gaap", "InterestExpenseNonoperating"), ("ifrs-full", "FinanceCosts")],   # cost sign: + = expense
    "tax":  [("us-gaap", "IncomeTaxExpenseBenefit"), ("ifrs-full", "IncomeTaxExpenseContinuingOperations")],
    "dac":  [("us-gaap", "DepreciationDepletionAndAmortization"), ("us-gaap", "DepreciationAmortizationAndAccretionNet"),
             ("us-gaap", "DepreciationAndAmortization"), ("ifrs-full", "DepreciationAndAmortisationExpense")],   # COMBINED D&A where a filer tags it as one number
    "dep":  [("us-gaap", "Depreciation")],           # ...else the sum of the two separate tags (GEV's shape)
    "amo":  [("us-gaap", "AmortizationOfIntangibleAssets"), ("us-gaap", "AmortizationOfIntangibleAssetsExcludingGoodwill")],
    "sh":  [("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),            # diluted share count — used ONLY to VALIDATE eps facts, never emitted
            ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic"),
            ("ifrs-full", "WeightedAverageShares"), ("ifrs-full", "AdjustedWeightedAverageShares")],
}

def cik_for(ticker):
    """The SEC filer id of a name from ITS REFERENCE RECORD (ref/, Polygon) — the one road (the SEC ticker map is not
    read); None when the record is absent or carries no CIK."""
    import earnings
    return earnings.cik_of(ticker)


def ensure_quarters(tk, now=None, flush=True):
    """THE quarters-store writer — the ingest (for the fact universe) and the chart's on-demand path (any viewed name)
    both come through here: {q: [...], fetched} from QUARTERS/{tk}.json, (re)fetched when the record is missing, when
    a newer quarter must exist (the EARN store's newest announcement postdates the newest stored quarter by more than
    a reporting lag), daily while EDGAR has no facts for the name (a 6-K filer without XBRL, a brand-new listing),
    and once on a schema upgrade. Atomic, per-writer temp name. Returns (record, fetched_now). A READ THAT MAY NOT ASK (asking) is given the
    record held, however old, and stops in words where none is."""
    import datetime as dt
    import time as _t
    import factstore as fs
    from paths import QUARTERS, fact_file
    import earnings
    f = fact_file(QUARTERS, tk)
    cur = fileio.read_json(f) if f.exists() else None
    import exchange_time as XT
    if XT.frozen():                                             # THE FROZEN WORLD (2026-10-31): the record as it stands - a proving instance asks the filings service nothing and writes no fact
        return cur, False
    if fs.is_absent(cur):                                       # EDGAR will never serve this filer (merged / dissolved / a fund): the absence IS the answer
        return cur, False
    stale = cur is None
    if not stale and not cur.get("q"):
        stale = fs.checked_older_than(QUARTERS, tk, 86400)      # daily, by the bookkeeping beside the fact (2026-09-08)
    if not stale and cur.get("q") and "oi" not in cur["q"][0]:
        stale = True
    if not stale:
        newest = max((r.get("end") or "" for r in cur["q"]), default="")
        ann = earnings.latest_announcement(tk)
        due = (ann and newest and (dt.date.fromisoformat(ann) - dt.date.fromisoformat(newest)).days > 20) \
           or (newest and (dt.date.today() - dt.date.fromisoformat(newest)).days > 100)
        if due and fs.checked_older_than(QUARTERS, tk, 86400):
            stale = True
    if not stale:
        return cur, False
    if not asking.allowed():
        if cur is None:
            raise asking.NotRead("%s's quarterly filings" % tk)
        return cur, False
    try:
        rec = quarters(tk)
    except Exception as e:
        if fs.terminal(e):                                      # companyfacts 404: this filer has no XBRL and never will
            out = fs.write_absent(QUARTERS, tk, "edgar-404", {"q": []}, now)
            if flush:
                fs.flush_checked(QUARTERS)
            return out, True
        raise
    out = fs.write(QUARTERS, tk, rec, now)
    if flush:                                                   # the on-demand path (a viewed name) has no sweep to flush for it
        fs.flush_checked(QUARTERS)
    return out, True


def sweep_quarters(tickers, progress=None, abort_after=5):
    """Make the QUARTERS store complete for `tickers` (the ingest's fact universe) and refresh the due names — the
    same contract as the other stores: expected − current = the work, atomic files, consecutive failures abort.
    A machine that gives no contact for the filings service (sec.contact) stops the pass here, before any name (earnings.sweep)."""
    sec.contact()
    import factstore as fs
    from paths import QUARTERS, fact_file
    rep = {"expected": len(tickers), "fetched": 0, "absent": 0, "errors": 0, "aborted": False}
    todo = [t for t in tickers]                                 # ensure_quarters decides per name (most are current: a cheap check)
    total = len(todo)
    if progress is not None:
        progress(0, total, "quarterly filings")
    consecutive = 0
    for n, t in enumerate(todo, 1):
        try:
            rec, did = ensure_quarters(t, flush=False)
            if did:
                rep["fetched"] += 1
                if fs.is_absent(rec):
                    rep["absent"] += 1                         # stored once - NOT an error, and it must never abort the pass
                import time as _t
                _t.sleep(0.12)                                 # stay well under SEC's 10 req/s
            consecutive = 0
        except Exception as e:
            rep["errors"] += 1
            consecutive += 1
            if rep["errors"] <= 3:
                print(f"  quarters {t} failed: {str(e)[:100]}", flush=True)
            if consecutive >= abort_after:
                rep["aborted"] = True
                break
        if progress is not None:
            progress(n, total, "quarterly filings")
    fs.flush_checked(QUARTERS)                                 # the pass's bookkeeping lands once, beside the facts
    present = sum(1 for t in tickers if fact_file(QUARTERS, t).exists())
    rep.update(present=present, missing=len(tickers) - present)
    return rep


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


def _quarterly(facts, sharesfrom=None):
    """{quarter_end: value} from period facts: direct ~13-week spans, plus differencing of
    consecutive YTD spans sharing a fiscal-year start (fills Q2-Q4 for YTD-only taggers).

    sharesfrom (NI period facts, passed for EPS only): COMMENSURABILITY guard on differencing.
    Per-share YTD values from different filings can sit on different share bases — the NOW
    incident: the FY2025 10-K tagged post-split EPS 1.67, the 10-Qs pre-split 2.2/1.84/2.4,
    and differencing produced Q4 EPS = 1.67 − 6.44 = −4.76 for a quarter with +$401M net
    income. Arithmetic was right, the bases weren't. So a differenced EPS is accepted only if
    the share count it implies (ΔNI / ΔEPS) is positive and within 2× of the share count the
    enclosing span implies (NI/EPS of the later YTD, one filing = one basis). NI/revenue are
    dollars — split-immune — and never need this."""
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
        for (s2, e2), v2 in facts.items():            # SEED the chain with the direct ~13-week span sharing this fiscal-year start: cash-flow statements tag ONLY YTD spans beyond Q1 (no discrete quarters), so without this seed Q2 = H1 − Q1 was never derivable (the GEV D&A gap)
            if s2 == s and 80 <= _days(s2, e2) <= 100:
                prev_end, prev_val = e2, v2
                break
        for e, v in rows:
            if prev_end is None:
                pass                                  # the first YTD span's own quarter came from the direct pass (Q1 == first YTD when durations overlap)
            elif e not in out and 80 <= _days(prev_end, e) <= 100:
                q = v - prev_val                      # Q(n) = YTD(n) − YTD(n−1): exact for NI/revenue, standard approximation for EPS
                if sharesfrom is not None and not _commensurate(q, v, sharesfrom.get((s, prev_end)), sharesfrom.get((s, e))):
                    q = None                          # mixed share bases -> the value is unknowable from these filings: absent and loud, never a lookalike
                if q is not None:
                    out[e] = q
            prev_end, prev_val = e, v
    return out


def _commensurate(eps_q, eps_span, ni_prev, ni_span):
    """True iff a differenced quarterly EPS sits on the same share basis as its enclosing YTD span.
    Without both NI spans there is no evidence either way -> accept (foreign YTD-only filers do
    carry ProfitLoss, so validation runs where the risk is)."""
    if ni_prev is None or ni_span is None:
        return True
    ni_q = ni_span - ni_prev
    if abs(eps_q) < 0.02 or abs(ni_q) < 5e6 or abs(eps_span) < 0.02 or abs(ni_span) < 5e6:
        return True                                   # near-breakeven: implied shares are noise, and the EPS is ~0 anyway
    shares_q, shares_span = ni_q / eps_q, ni_span / eps_span
    if shares_q <= 0 or shares_span <= 0:
        return False                                  # sign disagreement (the NOW case: +$401M NI, −4.76 "EPS")
    return 0.5 <= shares_q / shares_span <= 2.0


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


def _fiscal_for(fx):
    """{quarter_end: (fp, fy)} from the facts' own fiscal metadata — the company's label, never the
    calendar's. A 10-K's facts all carry fp="FY", so a ~13-week span (or a YTD-differenced final
    quarter) labeled FY IS the fiscal Q4; YTD spans keep their own fp (9-month YTD -> Q3 for the
    quarter that closes it). Earliest-filed wins, as everywhere."""
    per = {}
    for tax, tag in _CONCEPTS["ni"]:
        node = (fx.get(tax) or {}).get(tag)
        if not node:
            continue
        for facts in (node.get("units") or {}).values():
            for f in facts:
                s, e, fd, fp, fy = f.get("start"), f.get("end"), f.get("filed"), f.get("fp"), f.get("fy")
                if not (s and e and fd and fp):
                    continue
                lbl = "Q4" if fp == "FY" else fp
                if e not in per or fd < per[e][2]:
                    per[e] = (lbl, fy, fd)
    return {e: (lbl, fy) for e, (lbl, fy, _fd) in per.items()}


def eps_plausible(row):
    """A quarter's eps + ni must imply a sane share count (the BE filer scale-error implied 230K shares), |eps|
    must be < 400 (BKNG's ~$90 quarters are the legitimate extreme), and eps must not contradict NI's sign (YTD
    differencing across a SPLIT: NFLX -17.14 on +$2.4B). ONE detector, used by the store writer AND the manifest's
    TTM (a poisoned cache can't reach a P/E). True when eps is null (nothing to judge)."""
    eps, ni = row.get("eps"), row.get("ni")
    if eps is None:
        return True
    if abs(eps) > 400:
        return False
    if ni is not None and abs(eps) >= 0.02:
        implied = abs(ni / eps)
        if not (1e6 <= implied <= 5e10):
            return False
        if abs(eps) >= 0.05 and abs(ni) >= 2e7 and (eps > 0) != (ni > 0):
            return False
    return True


def quarters(ticker):
    """THE quarterly-fundamentals record for one name, from ONE companyfacts fetch (EDGAR is the origin: the
    company's own tagged filing, the day it exists — Polygon's financials lag filings by weeks-to-months and
    skip 6-K filers; the old FIN cache blended both and a press-release overlay, three roads to one field).
    {"q": [{end, fp, fy, rev, ni, eps, oi, da, intx, tax, other}, ...]} newest-first, up to 12 quarters:
      - eps: diluted, span-sanitized (scale-error repair / drop), differencing-commensurability-guarded, and
        gated by eps_plausible — an implausible value is NULLED (honest gap over a plausible-wrong P/E)
      - anatomy: other = ni − (oi − intx − tax) BY CONSTRUCTION (the stack always sums to NI); rows lacking
        oi or ni carry null anatomy (the panel skips them; the EPS bar / P/E still get eps)
    Every repair/drop prints — artifacts are LOUD, never silent."""
    cik = cik_for(ticker)
    if cik is None:
        return {"q": []}
    fx = json.loads(sec.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")).get("facts") or {}
    span = {m: _facts_for(fx, m) for m in _CONCEPTS}
    span["eps"] = _sanitize_eps(ticker, span["eps"], span["nix"], span["sh"])   # nix = EPS-definition numerator (validation only)
    per = {m: _quarterly(span[m], sharesfrom=span["nix"] if m == "eps" else None)
           for m in ("eps", "ni", "rev", "oi", "intx", "tax", "dac", "dep", "amo")}
    fisc = _fiscal_for(fx)
    rows = []
    for e in sorted(set(per["eps"]) | set(per["ni"]) | set(per["rev"]) | set(per["oi"]), reverse=True)[:12]:
        ni, oi = per["ni"].get(e), per["oi"].get(e)
        row = {"end": e, "fp": fisc.get(e, (None, None))[0], "fy": fisc.get(e, (None, None))[1],
               "rev": per["rev"].get(e), "ni": ni, "eps": per["eps"].get(e),
               "oi": None, "da": None, "intx": None, "tax": None, "other": None}
        if ni is not None and oi is not None:       # the anatomy needs both anchors; else the stack cannot sum honestly
            intx = per["intx"].get(e) or 0.0
            tax = per["tax"].get(e) or 0.0
            da = per["dac"].get(e)                    # combined tag wins; else Depreciation + AmortizationOfIntangibleAssets (never both paths — that would double-count)
            if da is None and (per["dep"].get(e) is not None or per["amo"].get(e) is not None):
                da = (per["dep"].get(e) or 0.0) + (per["amo"].get(e) or 0.0)
            row.update(oi=oi, da=da, intx=intx, tax=tax, other=ni - (oi - intx - tax))
        if not eps_plausible(row):
            print(f"  !! {ticker} {e}: derived eps {row['eps']} implausible against ni {ni} — nulled (honest gap)")
            row["eps"] = None
        rows.append(row)
    return {"q": rows}


if __name__ == "__main__":
    import sys
    for t in (sys.argv[1:] or ["GOOG", "ARM", "AAPL"]):
        q = quarters(t)["q"]
        print(f"\n{t}: {len(q)} quarters   (identity: ni = oi - intx - tax + other)")
        for r in q[:6]:
            b = lambda v: f"{v / 1e9:7.2f}B" if v is not None else "      -"
            print(f"  {r['fp'] or '??'} FY{r['fy'] or '????'} {r['end']}  eps {r['eps'] if r['eps'] is not None else '-':>6}  rev={b(r['rev'])} ni={b(r['ni'])} = oi={b(r['oi'])} - int={b(r['intx'])} - tax={b(r['tax'])} + other={b(r['other'])}  da={b(r['da'])}")
