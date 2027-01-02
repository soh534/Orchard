"""THE FACT-STORE CONTRACT — ONE shape for every per-name fact store (.local/cache/{reference,earn,quarters}).

The same absence was fixed three times in three days, one store at a time (prices -> company details ->
quarterly filings): each store re-invented "what do I still owe?", and each got it subtly differently, so a
name the source can NEVER serve left its store permanently incomplete and the app permanently "waiting"
(2026-08-19, found on a cold machine: AET / DISCA / DISCK / FRC / RTN / VOO carry a filer id, EDGAR 404s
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

A FACT FILE MOVES ONLY WHEN THE FACT CHANGES (2026-09-08). A re-fetch that returns exactly what is stored leaves
the file untouched - its mtime is the dataset's rebuild trigger (refresh.dataset_stale), and a stamp rewritten
inside it rebuilt the whole dataset and orphaned every world tree on every daily re-check of a name whose next
filing had not landed. WHEN a name was last checked is bookkeeping, and it lives BESIDE the facts: the folder's
_checked.json ({ticker: stamp}), read by every staleness rule (checked_at / checked_older_than), written by the
sweeps at their end (flush_checked) and every 200 checks in between. The index is built once from the records'
own `fetched` stamps where it does not exist yet (the migration off stamps-inside-facts).
"""

import fileio
import datetime as dt
import json
import os
import threading
import time
import urllib.error

from paths import fact_file, fact_ticker
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def _stamp(now=None):
    """ONE clock convention for every store: naive local ISO seconds — the same as the day-store header's
    `fetched`, calendar.json's `checked`, settle.json and the splits ledger, because ingest._due() compares
    them against a naive `now`. (A UTC-aware stamp here made _due raise "can't subtract offset-naive and
    offset-aware datetimes" and abort the whole facts step — caught by the ingest rig, 2026-08-19.)"""
    return (now or dt.datetime.now()).isoformat(timespec="seconds")


YOUNG = "written within the disk's tick"


def words(folder, of=lambda name: name.endswith(".json") and not name.startswith("_")):
    """THE DISK'S WORD OF EACH FILE `of` names in a folder (fileio.under_word's: the moment it was last written and its length) -> {name: [moment,
    length]}, no file opened. A file written within the disk's tick may be written again under the same word, so its word says so (YOUNG beside it): it
    is another word than the one it settles to, and who read the file while it was young is owed a look again. A folder no source has written yet
    holds none."""
    now, out = time.time_ns(), {}
    try:
        with os.scandir(folder) as it:
            for e in it:
                if of(e.name):
                    st = e.stat()
                    out[e.name] = [st.st_mtime_ns, st.st_size] + ([] if now - st.st_mtime_ns > fileio.TICK else [YOUNG])
    except FileNotFoundError:
        pass
    return out


CHECKED_INDEX = "_checked.json"                  # the folder's bookkeeping: {ticker: when last CHECKED} - beside the facts, never in them (no symbol carries "_")
_CK = {}                                         # folder -> {"map", "mtime", "dirty"}: the index, loaded once per process
_CK_LOCK = threading.Lock()
_CK_FLUSH_EVERY = 200                            # unflushed checks before the index is written mid-sweep (a crash loses at most this many: re-checked next pass)


def _ck_path(folder):
    return folder / CHECKED_INDEX


def _ck_disk(folder):
    p = _ck_path(folder)
    try:
        return fileio.read_json(p), fileio.stat(p).st_mtime
    except (OSError, ValueError):
        return None, None


def _ck_migrate(folder):
    """No index yet: build it ONCE from the records' own `fetched` stamps (the migration off stamps-inside-facts)."""
    m = {}
    if folder.exists():
        for name in os.listdir(folder):
            if not name.endswith(".json") or name.startswith("_"):
                continue
            try:
                st = fileio.read_json(folder / name).get("fetched")
            except (OSError, ValueError, AttributeError):
                continue
            if st:
                m[fact_ticker(name)] = st
    return m


def _ck(folder):
    """The folder's index: loaded once; re-read when another process wrote it (our unflushed entries win); built by
    migration when it does not exist. Under _CK_LOCK."""
    key = str(folder)
    ent = _CK.get(key)
    if ent is None:
        m, disk_m = _ck_disk(folder)
        if m is None:
            m = _ck_migrate(folder)
            ent = {"map": m, "mtime": None, "dirty": set(m)}
            _CK[key] = ent
            _ck_flush(folder)
        else:
            ent = {"map": m, "mtime": disk_m, "dirty": set()}
            _CK[key] = ent
        return ent
    try:
        disk_m = fileio.stat(_ck_path(folder)).st_mtime
    except FileNotFoundError:                                    # no index yet; met mid-replace it is read again (fileio), any other failure raises
        disk_m = None
    if disk_m is not None and disk_m != ent["mtime"]:       # another process wrote the index: take it, keep our unflushed entries
        m, disk_m2 = _ck_disk(folder)
        if m is not None:
            for t in ent["dirty"]:
                m[t] = ent["map"].get(t)
            ent["map"] = m
            ent["mtime"] = disk_m2
    return ent


def _ck_flush(folder):
    ent = _CK.get(str(folder))
    if ent is None or not ent["dirty"]:
        return
    folder.mkdir(parents=True, exist_ok=True)
    p = _ck_path(folder)
    tmp = p.with_name(f"{p.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(ent["map"]), encoding="utf-8")
    fileio.replace(tmp, p)
    ent["dirty"] = set()
    try:
        ent["mtime"] = fileio.stat(p).st_mtime
    except FileNotFoundError:
        ent["mtime"] = None


def checked_at(folder, ticker):
    """When `ticker` was last checked against its source (ISO, naive local) - None if never."""
    with _CK_LOCK:
        return _ck(folder)["map"].get(ticker)


def checked_older_than(folder, ticker, seconds, now=None):
    """Is the last check older than `seconds`? Never checked counts as older."""
    st = checked_at(folder, ticker)
    if not st:
        return True
    try:
        then = dt.datetime.fromisoformat(st)
    except ValueError:
        return True
    if then.tzinfo is not None:
        then = then.replace(tzinfo=None)
    return ((now or dt.datetime.now()) - then).total_seconds() > seconds


def note_checked(folder, ticker, now=None):
    """Bookkeeping: `ticker` was checked now - beside the facts, never in them."""
    with _CK_LOCK:
        ent = _ck(folder)
        ent["map"][ticker] = _stamp(now)
        ent["dirty"].add(ticker)
        if len(ent["dirty"]) >= _CK_FLUSH_EVERY:
            _ck_flush(folder)


def flush_checked(folder):
    """Write the folder's index: a sweep at its end, a lone on-demand check at once."""
    with _CK_LOCK:
        _ck_flush(folder)


def write(folder, ticker, payload, now=None):
    """Store one name's record (a FACT or an ABSENCE), stamped, atomically - ONLY IF THE FACT CHANGED. A re-fetch that
    returns what is already stored leaves the file untouched (its mtime is the dataset's rebuild trigger) and moves only
    the bookkeeping beside it. Returns the stored record. Written and checked are one moment: a check noted later than a record's `fetched` is one that changed nothing."""
    now = now or dt.datetime.now()
    rec = dict(payload)
    rec["fetched"] = _stamp(now)
    cur = read(folder, ticker)
    if cur is not None and {k: v for k, v in cur.items() if k != "fetched"} == {k: v for k, v in rec.items() if k != "fetched"}:
        note_checked(folder, ticker, now)
        return cur
    folder.mkdir(parents=True, exist_ok=True)
    f = fact_file(folder, ticker)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(rec))
    fileio.replace(tmp, f)
    note_checked(folder, ticker, now)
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
        return fileio.read_json(f)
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
    present = {fact_ticker(f) for f in os.listdir(folder) if f.endswith(".json") and not f.startswith("_")} if folder.exists() else set()   # the index is bookkeeping, not a record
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
    import scratch
    from pathlib import Path
    fails = []
    d = Path(scratch.folder(prefix="orchard-factstore-"))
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
        # THE FACT FILE MOVES ONLY WHEN THE FACT CHANGES (2026-09-08): a re-fetch that returns the stored payload leaves the file
        # and its stamp alone and moves the bookkeeping beside it; a changed payload rewrites; an absence re-confirmed is untouched;
        # the staleness reads the bookkeeping; the index is not a record; without an index it is seeded from the records' stamps
        import time as _t
        fA = fact_file(d, "AAA"); m0 = fA.stat().st_mtime; s0 = read(d, "AAA")["fetched"]
        _t.sleep(0.05)
        later = dt.datetime.now() + dt.timedelta(seconds=90)
        write(d, "AAA", {"q": [1, 2]}, later)
        if fA.stat().st_mtime != m0 or read(d, "AAA")["fetched"] != s0:
            fails.append("an unchanged fact was rewritten (its mtime is the dataset's rebuild trigger)")
        if checked_at(d, "AAA") != _stamp(later):
            fails.append(f"the check was not noted beside the fact: {checked_at(d, 'AAA')}")
        write(d, "AAA", {"q": [1, 2, 3]}, later)
        if read(d, "AAA")["q"] != [1, 2, 3] or read(d, "AAA")["fetched"] != _stamp(later):
            fails.append("a changed fact was not rewritten")
        mB = fact_file(d, "BBB").stat().st_mtime; _t.sleep(0.05)
        write_absent(d, "BBB", "edgar-404", {"q": []}, later)
        if fact_file(d, "BBB").stat().st_mtime != mB:
            fails.append("an absence re-confirmed was rewritten")
        if not checked_older_than(d, "AAA", 60, later + dt.timedelta(seconds=61)) or checked_older_than(d, "AAA", 60, later + dt.timedelta(seconds=10)):
            fails.append("checked_older_than does not read the bookkeeping")
        flush_checked(d)
        if not _ck_path(d).exists() or "_checked" in {fact_ticker(f) for f in os.listdir(d) if f.endswith(".json") and not f.startswith("_")}:
            fails.append("the index is missing or reads as a record")
        _CK.pop(str(d), None); _ck_path(d).unlink()              # no index: the next read seeds it from the records' own stamps
        if checked_at(d, "AAA") != _stamp(later) or not _ck_path(d).exists():
            fails.append(f"the migration did not seed the index from the records: {checked_at(d, 'AAA')}")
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
