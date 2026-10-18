"""THE REFERENCE STORE - what Polygon said about each name, and when (2026-10-19).

A reference fact - a listing's share counts, its name, type, filer id (CIK), industry code (SIC), whether the listing is live - is what the
source stated at a moment. Polygon's ticker reply is a snapshot of the moment it is asked, and it can stop stating a fact it stated
before: about 1,600 funds lost their share counts at Polygon after 2026-09-30 (ALLW: 62,050,000 shares then, none from 10-09), and the
store, which kept only the newest reply, wrote the blank over the count it held - the stocks with a share count fell from 11,316 to 9,663
in one afternoon's re-check (2026-10-18).

So a name's file keeps its STATEMENTS - each what Polygon said about these facts at a moment - in the order of the moments they describe:

    {"at": the moment it describes, "asked": the moment it was asked (later than `at` for a reply Polygon gave about an earlier moment),
     "detail": whether the detail endpoint answered (a live listing), "facts": {name, type, weighted_shares, class_shares, cik, sic}}

A statement is kept only when it says something the statement before it did not (a reply that says the same is a confirmation: only the
check is noted, beside the facts - factstore's bookkeeping - and the file does not move, so the world is rebuilt only for what changed).
THE RECORD (record) is derived on every read, never stored: each fact is the newest statement that states it - A REPLY THAT STATES NOTHING
ABOUT A FACT SAYS NOTHING NEW ABOUT IT, so the last count stands with the moment it was stated - and `active` is the newest statement's
`detail`. A name Polygon knows nothing about is one statement saying nothing, not live: present, never asked again.
"""

import exchange_time as XT
import factstore as fs
from paths import REF

FACTS = ("name", "type", "weighted_shares", "class_shares", "cik", "sic")
POLYGON = {"name": "name", "type": "type", "weighted_shares": "weighted_shares_outstanding", "class_shares": "share_class_shares_outstanding",
           "cik": "cik", "sic": "sic_code"}                 # each fact's key in Polygon's ticker reply


def moment_of(now):
    """The moment of a clock reading in the stores' convention (naive local, factstore._stamp)."""
    return XT.inst(now.astimezone())


def statement(raw, detail, at, asked=None):
    """What one reply said: Polygon's result dict ({} when it knows nothing), whether the detail endpoint answered, the moment it describes
    and the moment it was asked (the same unless Polygon was asked about an earlier moment)."""
    return {"at": at, "asked": at if asked is None else asked, "detail": bool(detail), "facts": {f: raw.get(POLYGON[f]) for f in FACTS}}


def _says(st):
    return (st["detail"], st["facts"])


def keep(folder, ticker, st, now=None):
    """Keep one statement in its place among the name's statements (by the moment it describes) - unless the statement before it says the
    same, which leaves the file untouched and notes the check beside it (factstore.write)."""
    cur = fs.read(folder, ticker)
    said = list(cur["said"]) if cur else []
    k = 0
    while k < len(said) and said[k]["at"] <= st["at"]:
        k += 1
    if k == 0 or _says(said[k - 1]) != _says(st):
        said.insert(k, st)
    return fs.write(folder, ticker, {"said": said}, now)


def derive(said):
    """The record of a name's statements: each fact the newest statement stating it (None when none has), `active` the newest statement's
    `detail`."""
    rec = {f: None for f in FACTS}
    for st in said:
        for f in FACTS:
            if st["facts"][f] is not None:
                rec[f] = st["facts"][f]
    rec["active"] = said[-1]["detail"]
    return rec


def record(ticker, folder=REF):
    """A name's reference record (derive), or None when the store has no statement for it yet."""
    cur = fs.read(folder, ticker)
    return derive(cur["said"]) if cur else None


def _selftest():
    """The statements by construction: a count stated then a reply without it - the count stands, the blank kept as said; the same reply
    again - a confirmation (the file untouched, the check noted); a reply about an earlier moment - placed before the newer ones and read
    under them; a name Polygon knows nothing about - present, not live; a delisting - the last statement's detail."""
    import datetime as dt
    import shutil
    import tempfile
    import time as _t
    from pathlib import Path
    fails = []
    d = Path(tempfile.mkdtemp(prefix="orchard-reference-"))
    try:
        t0, t1, t2 = dt.datetime(2026, 9, 18, 16, 59, 9), dt.datetime(2026, 10, 18, 16, 59, 9), dt.datetime(2026, 11, 17, 16, 59, 9)
        full = {"name": "Fund A", "type": "ETF", "share_class_shares_outstanding": 62050000, "cik": "0000000001"}
        bare = {"name": "Fund A", "type": "ETF", "cik": "0000000001"}
        keep(d, "ALLW", statement(full, True, moment_of(t0)), t0)
        keep(d, "ALLW", statement(bare, True, moment_of(t1)), t1)
        r = record("ALLW", d)
        said = fs.read(d, "ALLW")["said"]
        if not (r["class_shares"] == 62050000 and r["name"] == "Fund A" and r["active"] is True and len(said) == 2 and said[1]["facts"]["class_shares"] is None):
            fails.append(f"a reply without the count overwrote it, or the blank was not kept as said: {r} {said}")
        f_ = d / "ALLW.json"; mt = f_.stat().st_mtime; _t.sleep(0.05)
        keep(d, "ALLW", statement(bare, True, moment_of(t2)), t2)
        if f_.stat().st_mtime != mt or len(fs.read(d, "ALLW")["said"]) != 2 or fs.checked_at(d, "ALLW") != fs._stamp(t2):
            fails.append("a reply saying the same moved the file or was kept, or its check was not noted")
        about = XT.et("2026-10-01", "00:00")                               # Polygon asked, after both, about a moment between them
        keep(d, "ALLW", statement(dict(full, share_class_shares_outstanding=61000000), True, about, moment_of(t2)), t2)
        said = fs.read(d, "ALLW")["said"]
        if not ([s_["at"] for s_ in said] == [moment_of(t0), about, moment_of(t1)] and record("ALLW", d)["class_shares"] == 61000000 and said[1]["asked"] > said[2]["at"]):
            fails.append(f"a reply about an earlier moment is not placed by the moment it describes: {said}")
        keep(d, "ZZZQ", statement({}, False, moment_of(t0)), t0)
        rz = record("ZZZQ", d)
        if not (rz is not None and rz["active"] is False and all(rz[f] is None for f in FACTS) and fs.status(d, ["ZZZQ"])["missing"] == 0):
            fails.append(f"a name Polygon knows nothing about is not present and not live: {rz}")
        keep(d, "GONE", statement(full, True, moment_of(t0)), t0)
        keep(d, "GONE", statement({"name": "Fund A", "type": "ETF"}, False, moment_of(t1)), t1)
        rg = record("GONE", d)
        if not (rg["active"] is False and rg["class_shares"] == 62050000 and rg["cik"] == "0000000001"):
            fails.append(f"a delisting: the last statement's detail, the facts stated before it standing: {rg}")
        if record("NONE", d) is not None:
            fails.append("a name with no statement reads as a record")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("reference selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
