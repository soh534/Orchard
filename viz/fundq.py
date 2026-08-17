"""Per-ticker filed fundamentals for the chart: the quarterly diluted-EPS rows (FIN cache) and the guidance
cache, with their announcement-driven freshness — ONE place, used by /fin, /guidance and the events layer
(viz/events.py: EPS bars at the earnings markers). The freshness rule: the EARN cache knows when the company
last announced; a store whose newest quarter predates the newest announcement by more than a reporting lag is
stale BY DEFINITION (re-check daily until the quarter lands) — no per-store mtime guessing."""

import datetime as dt
import json
import time

from paths import EARN, FIN, CACHE_ROOT


def latest_announcement(tk):
    """Newest earnings-announcement date from the EARN cache ('' when unknown)."""
    try:
        return max((e.get("d") or "" for e in json.loads((EARN / f"{tk}.json").read_text()).get("events", [])), default="")
    except Exception:
        return ""


def quarters(tk):
    """{q: [{end, eps, ni, rev, fp, fy}, ...] newest first, ...} — the FIN cache, fetched on miss / when a
    newer quarter must exist (announcement-driven), re-checked daily when Polygon has no financials at all
    (foreign 6-K filers), re-fetched once on a schema upgrade."""
    import polygon_eps as pe
    import polygon_fetch as pf
    f = FIN / f"{tk}.json"
    cur = json.loads(f.read_text()) if f.exists() else None
    stale = cur is None
    if not stale and not cur.get("q"):
        stale = time.time() - f.stat().st_mtime > 86400
    if not stale and cur.get("q") and ("ni" not in cur["q"][0] or "fp" not in cur["q"][0]):
        stale = True
    if not stale:
        newest = max((r.get("end") or "" for r in cur["q"]), default="")
        ann = latest_announcement(tk)
        due = (ann and newest and (dt.date.fromisoformat(ann) - dt.date.fromisoformat(newest)).days > 20) \
           or (newest and (dt.date.today() - dt.date.fromisoformat(newest)).days > 100)
        if due and time.time() - f.stat().st_mtime > 86400:
            stale = True
    if stale:
        f.write_text(json.dumps(pe.fetch_merged(tk, pf._key())))   # Polygon base + EDGAR XBRL fill — real filed numbers the day they exist
    return json.loads(f.read_text())


def guidance(tk):
    """{filed_date: {action, ...}} — the read-only guidance cache (populated offline by researchv2/guidance.py);
    {} = never extracted for this name."""
    gf = CACHE_ROOT / "guid" / f"{tk}.json"
    return json.loads(gf.read_text()) if tk and gf.exists() else {}
