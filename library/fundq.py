"""Per-ticker filed fundamentals (keyed by the ticker a security carries today - a caller holding a permanent id asks through
dataset_query.ticker_now; a security whose ticker another took has none here): the QUARTERS store (EDGAR XBRL, ONE source — revenue, net income, diluted EPS and
the net-income anatomy per fiscal quarter; edgar_fin.quarters) and the guidance cache, with their announcement-driven
freshness — ONE place, used by /fin, /fundamentals, /guidance, the events layer (EPS bars) and the manifest's TTM EPS. The freshness rule: the EARN cache knows when the company
last announced; a store whose newest quarter predates the newest announcement by more than a reporting lag is
stale BY DEFINITION (re-check daily until the quarter lands) — no per-store mtime guessing."""

import env                                               # a process can start here (its rig): it stands where it was named (env.py)
import fileio
import json
import sys
from pathlib import Path

from paths import CACHE_ROOT
import exchange_time as XT


def latest_announcement(tk):
    """Newest earnings-announcement label among the announcements known by now ('' when none) - the EARN store's, cut at the instance's
    moment (born)."""
    return max((e["d"] for e in _announced(tk)), default="")


def quarters(tk):
    """{q: [{end, fp, fy, rev, ni, eps, oi, da, intx, tax, other}, ...] newest first, fetched} — the QUARTERS store,
    through THE writer (researchv2/edgar_fin.ensure_quarters): the ingest sweeps the fact universe through it; a
    viewed name outside that universe comes through here on demand — the same code, a different trigger. THE INSTANCE'S MOMENT
    BOUNDS EVERY READ: only the quarters known by now - a quarter is born at the first announcement after its end, or, the store
    naming none, at the moment the store learned it (born)."""
    import edgar_fin
    rec, _ = edgar_fin.ensure_quarters(tk)
    if rec is None or _learned(rec) <= XT.by_now(None):
        return rec
    ann = _announced(tk, every=True)
    rows = [r for r in rec.get("q") or [] if born(next((e["at"] for e in ann if e["d"] > (r.get("end") or "")), None), rec) <= XT.by_now(None)]
    return dict(rec, q=rows, fetched=_stamp_of(XT.by_now(None)))


def guidance(tk):
    """{filed_date: {action, ...}} — the read-only guidance cache (populated offline by researchv2/guidance.py);
    {} = never extracted for this name. THE INSTANCE'S MOMENT BOUNDS EVERY READ: only the entries known by now - an entry is born
    with the announcement filed under its label, or, none named there, when the cache learned it (its file's moment) (born)."""
    gf = CACHE_ROOT / "guid" / f"{tk}.json"
    if not (tk and gf.exists()):
        return {}
    g = fileio.read_json(gf)
    learned = int(fileio.stat(gf).st_mtime * 1e9)
    if learned <= XT.by_now(None):
        return g
    at = {e["d"]: e["at"] for e in _announced(tk, every=True)}
    return {k: v for k, v in g.items() if born(at.get(k), {"_learned": learned}) <= XT.by_now(None)}


def born(stated, rec):
    """THE MOMENT A FILED FACT IS KNOWN FROM (nanoseconds): the moment its filer stated it (an announcement's SEC acceptance), or, none
    stated, the moment the store learned it - never earlier than it can have been known, so a cut by it shows nothing learned after."""
    return int(stated) if stated is not None else _learned(rec)


def _learned(rec):
    """The moment a store learned a record: its `fetched` stamp (the stores' one convention: naive local ISO seconds)."""
    if "_learned" in rec:
        return int(rec["_learned"])
    import datetime as dt
    return int(dt.datetime.fromisoformat(rec["fetched"]).astimezone().timestamp() * 1e9)


def _stamp_of(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(int(t) / 1e9).isoformat(timespec="seconds")


def _announced(tk, every=False):
    """The EARN store's announcements as [{d: its label, at: its moment (born)}], oldest first - those known by now, or every one."""
    import datetime as dt
    from paths import EARN, fact_file
    f = fact_file(EARN, tk)
    if not (tk and f.exists()):
        return []
    rec = fileio.read_json(f)
    out = []
    for e in rec.get("events") or []:
        acc = e.get("acc")
        at = born(None if not acc else XT.inst(dt.datetime.fromisoformat(acc.replace("Z", "+00:00"))), rec)
        out.append({"d": e.get("d") or "", "at": at})
    out.sort(key=lambda e: e["d"])
    return out if every else [e for e in out if e["at"] <= XT.by_now(None)]


def _selftest():
    """THE INSTANCE'S MOMENT BOUNDS EVERY READ, at the filings' one reader: a hand company with two announced quarters, one guidance entry
    under each announcement and a store learned after both - on a clock between the two announcements the second quarter, its guidance and
    its announcement are not known; on a clock past the store's learning, everything is."""
    import os
    import tempfile
    import datetime as dt
    import edgar_fin
    import paths
    td = Path(tempfile.mkdtemp(prefix="orchard-fundq-"))
    earn, guid = td / "earn", td / "guid"
    earn.mkdir()
    guid.mkdir()
    fileio.write_json(paths.fact_file(earn, "ZZ"), {"fetched": "2026-02-01T00:00:00", "events": [{"d": "2025-11-05", "acc": "2025-11-05T21:00:00.000Z"},
                                                                                           {"d": "2026-01-28", "acc": "2026-01-28T21:00:00.000Z"}]})
    fileio.write_json(guid / "ZZ.json", {"2025-11-05": {"action": "raise"}, "2026-01-28": {"action": "cut"}})
    rec = {"fetched": "2026-02-01T00:00:00", "q": [{"end": "2025-12-31", "eps": 2.0}, {"end": "2025-09-30", "eps": 1.0}]}
    learned = int(dt.datetime.fromisoformat(rec["fetched"]).astimezone().timestamp() * 1e9)
    os.utime(guid / "ZZ.json", (learned / 1e9, learned / 1e9))
    real = (paths.EARN, globals()["CACHE_ROOT"], edgar_fin.ensure_quarters, XT.now_ns)
    between = XT.inst(dt.datetime(2025, 12, 1, tzinfo=dt.timezone.utc))
    try:
        paths.EARN, globals()["CACHE_ROOT"] = earn, td
        edgar_fin.ensure_quarters = lambda tk: (dict(rec), False)
        XT.now_ns = lambda: between
        early = ([r["end"] for r in quarters("ZZ")["q"]], sorted(guidance("ZZ")), latest_announcement("ZZ"))
        XT.now_ns = lambda: learned + 1
        late = ([r["end"] for r in quarters("ZZ")["q"]], sorted(guidance("ZZ")), latest_announcement("ZZ"))
    finally:
        paths.EARN, globals()["CACHE_ROOT"], edgar_fin.ensure_quarters, XT.now_ns = real
    ok = early == (["2025-09-30"], ["2025-11-05"], "2025-11-05") and late == (["2025-12-31", "2025-09-30"], ["2025-11-05", "2026-01-28"], "2026-01-28")
    print(("PASS" if ok else "FAIL") + "  THE INSTANCE'S MOMENT BOUNDS EVERY READ (fundq): on a clock between two announcements, the quarter announced after it, its "
          "guidance and its announcement are not known; on a clock past the store's learning, everything is  -- %s %s" % (early, late))
    print("RESULT: " + ("ALL PASS" if ok else "FAIL"))
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
