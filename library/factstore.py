"""THE FACT-STORE CONTRACT — ONE shape for every per-name fact store (.local/cache/{ref,earn,quarters}).

The same absence was fixed three times in three days, one store at a time (prices -> company details ->
quarterly filings): each store re-invented "what do I still owe?", and each got it subtly differently, so a
name the source can NEVER serve left its store permanently incomplete and the app permanently "waiting"
(2026-08-19, found on the cold laptop: AET / DISCA / DISCK / FRC / RTN / VOO carry a filer id, EDGAR 404s
them forever - merged or dissolved companies and a fund - and the chip could never reach "current").

The missing sentence, stated once, here:

    EXPECTED, MINUS WHAT CAN NEVER EXIST, EQUALS THE WORK.

So a per-name record is exactly one of three things, and every one of them carries a `fetched` stamp:

    a FACT       the source answered with data: the payload.
    an ABSENCE   the source answered "there is nothing here, and there never will be" - a 404 for a filer id
                 that belongs to a merged/dissolved company, a listing the detail endpoint no longer serves.
                 That IS a fact: stored ONCE (`absent` = why), never re-asked, and it COUNTS AS PRESENT, so
                 the store completes and every reader can say why the name is empty instead of guessing.
    missing      no record at all: the work still to do.

A TRANSIENT failure (network, timeout, 5xx, a rate limit) writes NOTHING - the name stays missing and the
next pass retries it. Only a terminal answer becomes an absence; `terminal(exc)` is the one place that line
is drawn, so no store may draw it differently.

Every write is atomic (temp + os.replace) under a per-writer temp name - the server and a script may refresh
the same name at the same moment - and every file name goes through paths.fact_file, which is case-safe
(Polygon's lowercase class/warrant suffixes are distinct symbols that Windows would otherwise fold together).
"""

import datetime as dt
import json
import os
import threading
import urllib.error

from paths import fact_file, fact_ticker


def _stamp(now=None):
    """ONE clock convention for every store: naive local ISO seconds — the same as the day-store header's
    `fetched`, calendar.json's `checked`, settle.json and the splits ledger, because ingest._due() compares
    them against a naive `now`. (A UTC-aware stamp here made _due raise "can't subtract offset-naive and
    offset-aware datetimes" and abort the whole facts step — caught by the ingest rig, 2026-08-19.)"""
    return (now or dt.datetime.now()).isoformat(timespec="seconds")


def write(folder, ticker, payload, now=None):
    """Store one name's record (a FACT or an ABSENCE), stamped, atomically. Returns the stored record."""
    rec = dict(payload)
    rec["fetched"] = _stamp(now)
    folder.mkdir(parents=True, exist_ok=True)
    f = fact_file(folder, ticker)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(rec))
    os.replace(tmp, f)
    return rec


def write_absent(folder, ticker, reason, empty=None, now=None):
    """The source will never serve this name: store that as the FACT it is, once. `empty` is the store's own
    empty payload (e.g. {"q": []}) so every reader keeps one shape and no reader special-cases an absence."""
    rec = dict(empty or {})
    rec["absent"] = reason
    return write(folder, ticker, rec, now)


def read(folder, ticker):
    """One name's record, or None when the store does not have it yet (unreadable counts as not-yet: the
    next pass rewrites it rather than the app trusting a torn file)."""
    f = fact_file(folder, ticker)
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None


def is_absent(rec):
    return bool(rec) and rec.get("absent") is not None


def terminal(exc):
    """THE line between "there will never be anything here" and "ask again later" - drawn once, for every
    store. 404 = the source says this name does not exist there (a merged filer, a dropped listing). Every
    other HTTP status and every transport failure is transient: the record stays missing and the pass retries."""
    return isinstance(exc, urllib.error.HTTPError) and exc.code == 404


def status(folder, expected):
    """EXPECTED - PRESENT = the work, for one store (cheap: file names only, never a read). An ABSENCE is a
    record, so it counts as present: a store whose remaining names can never be served IS complete."""
    present = {fact_ticker(f) for f in os.listdir(folder) if f.endswith(".json")} if folder.exists() else set()
    missing = [t for t in expected if t not in present]
    return {"expected": len(expected), "present": len(expected) - len(missing),
            "missing": len(missing), "missing_first": missing[:3]}


def count_absent(folder, expected):
    """How many of `expected` are stored ABSENCES (reads every record - for a report or an audit, never for
    the status path, which runs on every page load)."""
    n = 0
    for t in expected:
        if is_absent(read(folder, t)):
            n += 1
    return n


def _selftest():
    """The contract, by construction: a fact stores and reads back stamped; an absence counts as PRESENT and
    is recognisable; a transient failure is not terminal while a 404 is; status arithmetic follows."""
    import shutil
    import tempfile
    from pathlib import Path
    fails = []
    d = Path(tempfile.mkdtemp(prefix="orchard-factstore-"))
    try:
        exp = ["AAA", "BBB", "CCC", "DDD-E", "ADSw"]
        write(d, "AAA", {"q": [1, 2]})
        write_absent(d, "BBB", "edgar-404", {"q": []})
        write(d, "ADSw", {"q": []})                              # a lowercase class suffix must not collide with "ADSW"
        st = status(d, exp)
        if st != {"expected": 5, "present": 3, "missing": 2, "missing_first": ["CCC", "DDD-E"]}:
            fails.append(f"status arithmetic: {st}")
        if not (read(d, "AAA")["q"] == [1, 2] and read(d, "AAA")["fetched"]):
            fails.append("a fact does not read back stamped")
        if not (is_absent(read(d, "BBB")) and read(d, "BBB")["absent"] == "edgar-404" and read(d, "BBB")["q"] == []):
            fails.append("an absence is not recognisable / lost its empty shape")
        if is_absent(read(d, "AAA")) or is_absent(read(d, "ADSw")) or is_absent(None):
            fails.append("a fact reads as an absence")
        if read(d, "CCC") is not None:
            fails.append("a missing record does not read as None")
        if fact_file(d, "ADSw") == fact_file(d, "ADSW"):
            fails.append("case-safe file names collide")
        if not terminal(urllib.error.HTTPError("u", 404, "nf", None, None)):
            fails.append("a 404 is not terminal")
        for e in (urllib.error.HTTPError("u", 500, "err", None, None), urllib.error.HTTPError("u", 429, "slow", None, None),
                  urllib.error.URLError("dns"), TimeoutError(), OSError()):
            if terminal(e):
                fails.append(f"{type(e).__name__} judged terminal - a transient failure would be stored as a permanent absence")
        write(d, "CCC", {"q": []})                               # the store completes when the last name lands
        if status(d, exp)["missing"] != 1 or count_absent(d, exp) != 1:
            fails.append(f"after filling: {status(d, exp)} absent={count_absent(d, exp)}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("factstore selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
