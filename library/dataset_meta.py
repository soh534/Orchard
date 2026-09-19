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
from zoneinfo import ZoneInfo

import pandas as pd

from paths import EARN, QUARTERS, fact_file

ET = ZoneInfo("America/New_York")               # earnings acceptanceDateTime is UTC; the 4pm close cutoff is Eastern
HERE = Path(__file__).resolve().parent
START = "2018-01-01"
WATCHLIST = HERE / "data" / "watchlist.txt"              # tracked in git (syncs across machines), unlike the local data

# --- Reused-ticker / entity-splice repairs (from the 2026-07 reality-twist audit) ---
# Some S&P symbols were REUSED across a rename or reverse-merger, so Polygon's
# aggregates for the CURRENT symbol also carry a PREDECESSOR (or unrelated) entity's
# bars. sp500_changes.csv records index adds/removes but NO renames, so PIT masking
# (keyed on the current symbol) admits the impostor leg -> a foreign company's prices
# splice onto the head of the series, fabricating multi-hundred-percent "returns" in
# the treemap / momentum score / profile. Keep ONLY the current identity's leg.
#   "last-block" : drop everything before the most-recent contiguous non-null run
#                  (the impostor leg sits before a null delisting gap)
#   "YYYY-MM-DD" : hard cutoff for a GAPLESS reverse-merger (no null gap to split on)
SPLICE_REPAIRS = {
    "META": "last-block",   # Meta Materials MMAT (~$12-17, 2021-22) vs Meta Platforms (FB->META, Jun 2022)
    "GEN":  "last-block",   # sub-$3 penny stock vs Gen Digital (NLOK->GEN, Nov 2022)
    "BNY":  "last-block",   # ~$10 small-cap vs BNY Mellon (BK->BNY, 2026)
    "WTW":  "last-block",   # Weight Watchers ~$19-103 vs Willis Towers Watson (WLTW->WTW, Jan 2022)
    "CTRA": "last-block",   # micro-cap vs Coterra (COG->CTRA, Oct 2021)
    "IR":   "2020-03-02",   # old Ingersoll-Rand plc ~$130, before the Gardner-Denver reverse-merger
    "SPCX": "last-block",   # "SPAC and New Issue ETF" ~$22 (2020-26, wound down Apr 2026) vs SpaceX (IPO Jun 12, 2026) — caught by the audit's continuity check the day the name joined the watchlist
    "RVI": "last-block",    # Retail Value Inc ~$3 (SITE Centers liquidating spin-off; to OTC as RVIC Apr 2022, dissolved Jun 2022) vs Robinhood Ventures Fund I (closed-end private-company fund, IPO $25 on NYSE Mar 6, 2026) — the extras safety net's first catch, one rebuild after it shipped
}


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


def _last_block_start(close):
    """Index of the first day of the most-recent contiguous non-null run in `close`."""
    nn = close.notna().values
    end = len(nn) - 1
    while end >= 0 and not nn[end]:
        end -= 1
    if end < 0:
        return None
    start = end
    while start - 1 >= 0 and nn[start - 1]:
        start -= 1
    return start


def _splice_keep(ticker, close):
    """Boolean keep-mask (aligned to close.index) that nulls the impostor leg of a
    reused ticker, or None when the ticker needs no repair."""
    rule = SPLICE_REPAIRS.get(ticker)
    if rule is None:
        return None
    if rule == "last-block":
        s = _last_block_start(close)
        return None if s is None else (close.index >= close.index[s])
    return close.index >= pd.Timestamp(rule)


def _splice_warn(ticker, close):
    """Safety net for FUTURE reuses: warn if `close` shows an un-repaired entity-splice
    signature — a null gap >=6 trading days across which the price LEVEL jumps >2.5x or
    <0.4x (a continuous re-admission of the SAME company sits near ratio 1 and is left alone)."""
    if ticker in SPLICE_REPAIRS:
        return None
    vals = close.values
    idx = close.index
    last_v = None
    last_i = None
    for k in range(len(vals)):
        v = vals[k]
        if pd.isna(v):
            continue
        if last_i is not None and (k - last_i) >= 6 and last_v and v > 0 and last_v > 0:
            ratio = v / last_v
            if ratio > 2.5 or ratio < 0.4:
                return (f"{ticker}: {idx[last_i].date()} {last_v:.2f} -> {idx[k].date()} {v:.2f} "
                        f"across a {k - last_i}-day gap (x{ratio:.1f}) — possible reused ticker / entity splice")
        last_v = v
        last_i = k
    return None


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
    """(ET date, after_close?) for one earnings 8-K: the release time in Eastern and whether it was after the 4pm close."""
    acc = ev.get("acc")
    if acc:
        et = datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(ET)
        return et.strftime("%Y-%m-%d"), (et.hour * 60 + et.minute) >= 16 * 60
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
