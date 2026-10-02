"""The dataset's METADATA helpers — the per-name facts build_dataset.py attaches to the price rows:
reused-ticker splice repairs, TTM EPS (with its plausibility gate), the earnings-marker positions, the
SIC -> sector map, the watchlist reader. Pure disk reads of the fact caches (paths.FIN / EARN); no
network, no prices (those are the day store's, see daystore.py / ingest.py).

Successor of polygon_build.py, which assembled the browser's data.js from per-ticker aggs — data.js is
retired (the browser queries the server), the aggs with it; only these helpers were still imported.
"""

import bisect
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from paths import EARN, QUARTERS, fact_file
import exchange_time as XT

HERE = Path(__file__).resolve().parent
START = "2018-01-01"
WATCHLIST = HERE / "data" / "watchlist.txt"              # tracked in git (syncs across machines), unlike the local data

# Reused tickers are no longer repaired here by hand (eight symbols, each by deleting the earlier company): library/identity.py
# asks the source who every ticker was on each day, and build_dataset keeps one record per SECURITY - the ended one included (2026-09-22).


def _eps_ttm(t):
    """TTM diluted EPS: the 4 most recent quarters from the QUARTERS store (EDGAR XBRL, one source). Null unless
    all 4 are present (partial sums fabricate P/Es). CURRENT ttm -- historical slider days price today's
    earnings, not point-in-time ones. Plausibility: edgar_fin.eps_plausible, THE one detector (the store writer
    already nulls implausible quarters; this re-check means a poisoned cache can't reach a P/E either) -- any
    violation -> the whole ttm is honestly ABSENT and the build says so out loud."""
    from edgar_fin import eps_plausible
    f = QUARTERS / f"{t}.json"
    if not f.exists():
        return None
    rows = json.loads(f.read_text()).get("q", [])[:4]
    q = []
    for x in rows:
        if x.get("eps") is None:
            continue
        if not eps_plausible(x):
            print(f"  !! {t} {x.get('end')}: EPS {x['eps']} vs NI {x.get('ni')} implausible -- ttm suppressed (fix the QUARTERS store)")
            return None
        q.append(x["eps"])
    if len(q) < 4:
        return None
    imp = [abs(x["ni"] / x["eps"]) for x in rows
           if x.get("eps") is not None and x.get("ni") is not None and abs(x["eps"]) >= 0.02]
    if len(imp) >= 2 and max(imp) / min(imp) > 3:  # share-count BREAK inside the ttm (a split): summing as-reported
        print(f"  !! {t}: implied share count jumps x{max(imp) / min(imp):.0f} inside the ttm (split?) -- ttm suppressed until share-normalized EPS is built")
        return None                                # pre- and post-split quarters fabricates the ttm (the BKNG case)
    return round(sum(q), 4)


def _watchlist():
    """The watchlist (researchv2/watchlist.txt), dash-form, comments stripped."""
    if not WATCHLIST.exists():
        return []
    out = []
    for line in WATCHLIST.read_text().splitlines():
        s = line.split("#", 1)[0].strip().upper().replace(".", "-")
        if s:
            out.append(s)
    return out


def company_shares(weighted, cls):
    """THE share-count derivation for market cap — COMPANY-LEVEL: Polygon's weighted count across every
    class when it computed one (~6k issuers, the multi-class names among them), else the listing's own class count,
    which IS the whole for a single-class issuer or a fund (ETF units). Neither -> None: an unknown, never 0."""
    return weighted or cls or None


def issuer_groups(members):
    """{cik: [member records]} for issuers with MORE THAN ONE common/ADR listing in the dataset (type CS or ADRC,
    kind stock, a CIK): the candidates for one-company sizing. Everything else is its own issuer."""
    by = {}
    for m in members:
        cik = m.get("cik")
        if cik and m.get("kind", "stock") == "stock" and m.get("type") in ("CS", "ADRC"):
            by.setdefault(cik, []).append(m)
    return {cik: ms for cik, ms in by.items() if len(ms) > 1}


def issuer_primaries(members, liquidity):
    """{ticker: primary ticker} — THE issuer derivation (company-level market cap, with no double count):
    listings that share a CIK are one company; among an issuer's common/ADR listings the PRIMARY is the MOST TRADED
    one (`liquidity` = TOTAL dollar volume over the listing's life, computed from the dataset by the caller —
    GOOGL over GOOG, BRK-B over BRK-A, BBD over BBDO's preferred ADR; tie -> alphabetical; the class share count is
    no discriminator: Polygon leaves it null on many commons and fills it on their preferreds). The primary carries
    the company's market cap on every day it trades; a sibling class sizes as unknown on those days ("a class of
    <primary>") and carries the cap itself only on days the primary has no price (a renamed or re-listed issuer: the
    old ticker and the new share a CIK but never trade together). Preferreds, warrants, units, funds never carry an
    issuer's cap. A name without a CIK, or alone under its CIK, is its own primary."""
    out = {}
    for cik, ms in issuer_groups(members).items():
        p = sorted(ms, key=lambda m: (-(liquidity.get(m["t"]) or 0.0), m["t"]))[0]["t"]
        for m in ms:
            out[m["t"]] = p
    return out


def carries_cap(m, primary_px_at_i):
    """Does listing m carry its issuer's market cap on this day? True unless it is a sibling class whose primary
    listing has a price that day (then the primary carries it). `primary_px_at_i` = the primary's close at i, or None."""
    ip = m.get("issuer_primary")
    if not ip or ip == m["t"]:
        return True
    return primary_px_at_i is None


def display_sector(gics, sic, kind, family):
    """THE display-sector derivation (sector, src): the ONE place the classification FACTS become one label.
    A MACRO instrument (family = its dataset_query.MACRO_FAMILY entry, None for every other name) is its FAMILY
    (a fund has no industry, so under the sectors grouping it sits with its family - rates,
    credit, fx, crypto, metals, energy, agri), labelled 'macro · <family>' so it never merges with a GICS sector
    of the same word (macro energy funds are not oil companies) — src "macro"; else
    gics (S&P's own, from the CSV) where we have it — src "gics"; else our SIC-range mapping (_sic_sector) —
    src "sic" (a heuristic wearing the same 11 names, so the label is honest only WITH its src); a commodity
    ETF is its own kind — src "kind"; nothing known -> "Other" — src "none". Computed when the dataset loads
    (dataset_query._load) so the manifest stores the facts, never the label, and every reader - the slice,
    /members, the server's own derivations - holds the same one."""
    if family:
        return "macro · " + family, "macro"
    if kind == "commodity":
        return "Commodities", "kind"
    if gics:
        return gics, "gics"
    if sic:
        sec = _sic_sector(sic)
        return sec, ("sic" if sec != "Other" else "none")
    return "Other", "none"


def _sic_sector(sic):
    try:
        s = int(sic)
    except (TypeError, ValueError):
        return "Other"
    for lo, hi, sec in [
        (100, 999, "Materials"), (1000, 1499, "Materials"), (1500, 1799, "Industrials"),
        (2000, 2199, "Consumer Staples"), (2830, 2836, "Health Care"), (2800, 2899, "Materials"),
        (2900, 2999, "Energy"), (1300, 1399, "Energy"),
        (3500, 3599, "Information Technology"), (3600, 3699, "Information Technology"),
        (3700, 3716, "Consumer Discretionary"), (3717, 3799, "Industrials"),
        (3800, 3899, "Health Care"), (4000, 4799, "Industrials"),
        (4800, 4899, "Communication Services"), (4900, 4999, "Utilities"),
        (5000, 5199, "Consumer Discretionary"), (5200, 5999, "Consumer Discretionary"),
        (6000, 6399, "Financials"), (6500, 6599, "Real Estate"), (6700, 6799, "Financials"),
        (7000, 7299, "Consumer Discretionary"), (7300, 7399, "Information Technology"),
        (7800, 7999, "Communication Services"), (8000, 8099, "Health Care"),
    ]:
        if lo <= s <= hi:
            return sec
    return "Other"


def _reaction_anchor(ev):
    """(ET date, after_close?) for one earnings 8-K: the release time in exchange time and whether it was after that session's close (the calendar's: an early close at 13:00)."""
    acc = ev.get("acc")
    if acc:
        et = datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(XT.ET)
        d = et.strftime("%Y-%m-%d")
        cal = XT.Calendar.xnys()
        return d, (not cal.has(d)) or XT.inst(et) >= cal.close(d)        # after the session's own close (an early close at 13:00); a day with no session trades on the next
    return ev.get("d"), True                         # no timestamp -> assume after-close on the filing date


def _earn_pos(t, dates):
    """Earnings 8-K 2.02 events -> fractional x = (reaction-session index) - 0.5: the line sits in the overnight
    GAP just before the first session that trades on the news (next session if after-close, that session if pre-open)."""
    ef = fact_file(EARN, t)
    if not ef.exists():
        return []
    obj = json.loads(ef.read_text())
    events = obj.get("events", []) if isinstance(obj, dict) else []
    out = []
    for ev in events:
        d, amc = _reaction_anchor(ev)
        r = bisect.bisect_right(dates, d) if amc else bisect.bisect_left(dates, d)   # first session that opens on the news
        if 0 <= r < len(dates):
            out.append(r - 0.5)                      # in the gap immediately before the reaction candle
    return sorted(set(out))
