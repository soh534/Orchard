"""Company guidance per earnings release — extracted by the local LLM, source-verified.

WHAT: for each earnings 8-K press release, the company-level full-year guidance it states —
action (initiate/raise/affirm/lower/mixed) + revenue / adjusted-EBITDA-margin / free-cash-flow
ranges, with the prior range when the release names what changed. Validated on GE Vernova:
9/9 releases matched a regex ground truth exactly, every number source-verified.

KNOWN BOUNDARY (the GEV lesson): guidance UPDATES ride the earnings release, but guidance
INITIATION can happen at December investor updates that are sometimes never filed with EDGAR
at all — an earnings-only extractor sees raises whose baseline it never saw. The `prior_*`
fields quoted inside each release recover most of it; the initiation event itself is out of
scope here and would need the IR feed.

Populate:  python guidance.py TICKER [N]   (newest N releases, default 8; ~2 min each on CPU)
Serve: viz/serve.py exposes the cache read-only at /guidance?ticker= — the hover shows a
guidance line only when a verified record exists for that announcement. No cache, no line.
"""

import json
import re
from pathlib import Path

from paths import CACHE_ROOT
from edgar_text import _get, _strip, _day, press_exhibit  # noqa: F401 (_day re-exported pattern)

CACHE = CACHE_ROOT / "guid"           # {ticker}.json: {announce_date: {action, revenue, ..., verified}}
CACHE.mkdir(parents=True, exist_ok=True)

SCHEMA = ('{"guidance_year": string|null, "action": "initiate"|"raise"|"affirm"|"lower"|"mixed"|null, '
          '"revenue": string|null, "prior_revenue": string|null, '
          '"ebitda_margin": string|null, "prior_ebitda_margin": string|null, '
          '"fcf": string|null, "prior_fcf": string|null, "other": string|null}')


def _window(txt):
    """Guidance-bearing contexts, deduped and joined — the LLM reads ~7K chars, not the whole release."""
    spans = []
    for m in re.finditer(r"guidance|outlook|expects?\b|reaffirm|raising|initiat", txt, re.I):
        s, e = max(0, m.start() - 250), min(len(txt), m.start() + 1100)
        if "$" in txt[s:e] or "%" in txt[s:e]:
            if spans and s <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], e))
            else:
                spans.append((s, e))
    return " [...] ".join(txt[s:e] for s, e in spans)[:7000]


def _releases(cik, limit):
    """[(filing_date, accession, exhibit_name)] for the newest `limit` earnings releases. Matched by an
    EX-99 exhibit being present (by SGML TYPE, per-company filenames are whim) — NOT by item 2.02
    alone (GEV's 2Q25 rode an item-2.01 8-K). FOREIGN private issuers file their releases as 6-K
    exhibits, never 8-Ks (the NBIS gap: scanning 8-Ks only made every foreign name invisible)."""
    sub = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    rec = sub["filings"]["recent"]
    out = []
    for i in range(len(rec["form"])):
        if not (rec["form"][i].startswith("8-K") or rec["form"][i].startswith("6-K")) or len(out) >= limit:
            continue
        accn = rec["accessionNumber"][i].replace("-", "")
        try:
            name = press_exhibit(cik, accn)
        except Exception:
            continue
        if name:
            out.append((rec["filingDate"][i], accn, name))
    return out


def fill(ticker, limit=8):
    import llm
    import edgar_fin
    cik = edgar_fin.cik_for(ticker)
    if cik is None:
        print(f"{ticker}: no CIK")
        return
    store_f = CACHE / f"{ticker}.json"
    store = json.loads(store_f.read_text()) if store_f.exists() else {}
    for filed, accn, name in _releases(cik, limit):
        if filed in store:
            continue
        txt = _strip(_get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{name}").decode("utf-8", "ignore"))
        win = _window(txt)
        if not win:
            store[filed] = {"action": None}          # a release with no guidance language: recorded so it isn't re-fetched
            store_f.write_text(json.dumps(store, indent=1))
            continue
        print(f"{ticker} {filed}: extracting guidance ...", flush=True)
        got = llm.extract_json(
            f"This is {ticker}'s earnings press release filed {filed}. Extract the COMPANY-LEVEL financial "
            "guidance it gives for the FULL YEAR (revenue, adjusted EBITDA margin, free cash flow — or the "
            "closest company-level guided metrics it uses). action: did they initiate, raise, affirm, lower, "
            "or give a mixed update vs prior guidance? revenue/ebitda_margin/fcf: the guided range exactly "
            "as stated. prior_*: the previous range if the text states what it changed from. "
            "other: one short sentence of any other notable company-level guidance (e.g. EPS, subscription revenue).",
            SCHEMA, win)
        ver = True
        if got:
            for k, v in got.items():
                if v is None or k in ("action", "guidance_year"):
                    continue
                nums = re.findall(r"\d+(?:\.\d+)?", str(v))
                if nums and not all(llm.source_has(n, win) for n in nums):
                    ver = False                      # a number the release doesn't contain: the record is kept but marked
        store[filed] = {**(got or {"action": None}), "verified": ver}
        store_f.write_text(json.dumps(store, indent=1))
        print(f"  -> {store[filed].get('action')} rev={store[filed].get('revenue')} verified={ver}", flush=True)


if __name__ == "__main__":
    import sys
    args = sys.argv[1:] or ["GEV"]
    n = int(args[1]) if len(args) > 1 and args[1].isdigit() else 8
    fill(args[0].upper(), n)
