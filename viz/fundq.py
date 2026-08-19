"""Per-ticker filed fundamentals: the QUARTERS store (EDGAR XBRL, ONE source — revenue, net income, diluted EPS and
the net-income anatomy per fiscal quarter; edgar_fin.quarters) and the guidance cache, with their announcement-driven
freshness — ONE place, used by /fin, /fundamentals, /guidance, the events layer (EPS bars) and the manifest's TTM EPS. The freshness rule: the EARN cache knows when the company
last announced; a store whose newest quarter predates the newest announcement by more than a reporting lag is
stale BY DEFINITION (re-check daily until the quarter lands) — no per-store mtime guessing."""

import datetime as dt
import json
import time

import os

from paths import EARN, QUARTERS, CACHE_ROOT


def latest_announcement(tk):
    """Newest earnings-announcement date from the EARN cache ('' when unknown)."""
    try:
        return max((e.get("d") or "" for e in json.loads((EARN / f"{tk}.json").read_text()).get("events", [])), default="")
    except Exception:
        return ""


def quarters(tk):
    """{q: [{end, fp, fy, rev, ni, eps, oi, da, intx, tax, other}, ...] newest first, fetched} — the QUARTERS store,
    fetched on miss / when a newer quarter must exist (announcement-driven), re-checked daily while EDGAR has no
    facts for the name (a 6-K filer without XBRL, a brand-new listing), re-fetched once on a schema upgrade."""
    import edgar_fin
    f = QUARTERS / f"{tk}.json"
    cur = json.loads(f.read_text()) if f.exists() else None
    stale = cur is None
    if not stale and not cur.get("q"):
        stale = time.time() - f.stat().st_mtime > 86400
    if not stale and cur.get("q") and "oi" not in cur["q"][0]:
        stale = True
    if not stale:
        newest = max((r.get("end") or "" for r in cur["q"]), default="")
        ann = latest_announcement(tk)
        due = (ann and newest and (dt.date.fromisoformat(ann) - dt.date.fromisoformat(newest)).days > 20)            or (newest and (dt.date.today() - dt.date.fromisoformat(newest)).days > 100)
        if due and time.time() - f.stat().st_mtime > 86400:
            stale = True
    if stale:
        rec = edgar_fin.quarters(tk)
        rec["fetched"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")   # atomic, and a per-writer temp name: the server and a script may both refresh the same name (a shared temp name made the second writer fail on Windows)
        tmp.write_text(json.dumps(rec))
        os.replace(tmp, f)
    return json.loads(f.read_text())


def guidance(tk):
    """{filed_date: {action, ...}} — the read-only guidance cache (populated offline by researchv2/guidance.py);
    {} = never extracted for this name."""
    gf = CACHE_ROOT / "guid" / f"{tk}.json"
    return json.loads(gf.read_text()) if tk and gf.exists() else {}
