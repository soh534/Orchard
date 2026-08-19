"""Per-ticker filed fundamentals: the QUARTERS store (EDGAR XBRL, ONE source — revenue, net income, diluted EPS and
the net-income anatomy per fiscal quarter; edgar_fin.quarters) and the guidance cache, with their announcement-driven
freshness — ONE place, used by /fin, /fundamentals, /guidance, the events layer (EPS bars) and the manifest's TTM EPS. The freshness rule: the EARN cache knows when the company
last announced; a store whose newest quarter predates the newest announcement by more than a reporting lag is
stale BY DEFINITION (re-check daily until the quarter lands) — no per-store mtime guessing."""

import json
import sys
from pathlib import Path

_RESEARCH = Path(__file__).resolve().parent.parent / "researchv2"   # paths / earnings / edgar_fin live here
if str(_RESEARCH) not in sys.path:
    sys.path.insert(0, str(_RESEARCH))
from paths import CACHE_ROOT


def latest_announcement(tk):
    """Newest earnings-announcement date from the EARN store ('' when unknown) — researchv2/earnings.py's, the one reader."""
    import earnings
    return earnings.latest_announcement(tk)


def quarters(tk):
    """{q: [{end, fp, fy, rev, ni, eps, oi, da, intx, tax, other}, ...] newest first, fetched} — the QUARTERS store,
    through THE writer (researchv2/edgar_fin.ensure_quarters): the ingest sweeps the fact universe through it; a
    viewed name outside that universe comes through here on demand — the same code, a different trigger."""
    import edgar_fin
    rec, _ = edgar_fin.ensure_quarters(tk)
    return rec


def guidance(tk):
    """{filed_date: {action, ...}} — the read-only guidance cache (populated offline by researchv2/guidance.py);
    {} = never extracted for this name."""
    gf = CACHE_ROOT / "guid" / f"{tk}.json"
    return json.loads(gf.read_text()) if tk and gf.exists() else {}
