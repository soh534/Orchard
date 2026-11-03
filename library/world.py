"""THE WORLD (2026-10-12, the world program's step 1).

THE SECURITIES AND THEIR FACTS, BY MOMENT (facts.json): one record per security - its permanent id (identity.permanent_id), the tickers
it carried as stretches of moments, its splits as moments (the start of the trading day a split applies from), its S&P membership as
stretches of moments (a change effective before the open: the day's start), its earnings releases as moments (the open of the first
session that trades on the news), its life (a stretch of moments: the start of its first candle to the end of its last - OPEN TO THE
RIGHT, None, while its listing is active: Polygon's `active` in the reference record; a security whose ticker a later one carries has
ended), and the facts the sources hold
without a date - today's: name, type, SIC, CIK, GICS, shares, the latest TTM EPS. EACH FROM EXACTLY ONE SOURCE:
    name / type / shares / class_shares / sic / cik   Polygon reference (ref/), for every holder; the ledger's facts for a security that no longer holds its ticker
    gics                                               data/sp500_members.csv, only names the CSV lists
    kind                                               the commodity-ETF list (COMMODITIES): commodity | stock
    eps                                                QUARTERS store (EDGAR XBRL), TTM diluted (dataset_meta._eps_ttm), holders only
    earn                                               EARN store (EDGAR 8-K 2.02), holders only
    stretches / split_moments / holder                 the identity ledger (identity.py) and the split feed, by security
    sp                                                 data/sp500_*.csv via sp500_universe, by the label on the day
  market cap is NOT a field (shares x close, computed where it is read); the display sector is derived at load (dataset_meta.display_sector).
Built from the identity ledger brought current over every ticker's priced sessions in the candle store (the whole-market read:
candle_store.read_ints by scope - before a security exists, only tickers do), the split feed, the index's change list and the fact
caches; written atomically; rebuilt when any of them moved past it (stale).

THE MATRIX OF A SET AT A SIZE ({size}/{set}.json naming its cube, {set}~<built>.bin): names x THE SLOTS OF THE ONE CUT over the set's stretch, each cell what the one
accessor returns (candles.rows: real units, every known split applied by moment, NaN where there is no candle) - built name by name
through the accessor, kept on this machine as a memory-mapped float64 cube [name, slot, field] with its slots (start, end moments),
its ids and each name's first and last slot. EACH BUILD WRITES A NEW CUBE FILE and then replaces the json that names it (2026-10-13):
a reader maps the cube, and Windows refuses to replace a mapped file - the live server maps it in the very process whose worker
rebuilds it, and the dev server and the gate's suite map the same one; the json is read whole, never mapped, so it is replaced as
before. A cube the json no longer names is swept at the next build; one a process still maps is refused and left for a later sweep.
The world set at one size is what dataset_query serves to every consumer of the old
per-day dataset (securities.bin, one row per trading day - retired) until steps 2-6 ask by (set, size, stretch); a set at another size
over a stretch is the same build over that stretch (step 2+). A matrix belongs to the facts it was built with (facts_built).

THE LIQUIDITY FLOOR over slots (floor_mask): the rule unchanged - the median of a TRADING DAY's dollars (its close x its shares) over the
last LOOK trading days ended by the candle's end, none until MIN_OBS are in, >= floor - a trading day is a calendar unit: its shares are
the sum of its candles', its close the last of them, so the number is the same at every candle size by construction.

Run: python world.py            (the facts, then the world matrix at 1D, when stale)
     python world.py --selftest (the rigs: the facts' provenance on the built file, the matrix laid by hand, the floor over slots by hand)"""
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import fileio
import paths
import exchange_time as XT
from paths import WORLD, fact_file
import reference

SET = "@world"                                           # the world set: every security the store holds
FIELDS = ("o", "h", "l", "c", "v", "vw", "n")            # the matrix's fields: the one accessor's columns (v in shares; n a count)
EVERY_PART = (True, True, True)
LOOK = 63                                                # trading days the liquidity floor's median looks back over
MIN_OBS = 30                                             # ... and needs before it judges
COMMODITIES = ["GLD", "IAU", "SLV", "CPER", "PPLT", "PALL", "DBB", "USO", "BNO", "UNG",
               "UGA", "DBA", "CORN", "WEAT", "SOYB", "CANE", "DBC", "PDBC"]
HERE = Path(__file__).resolve()


class IdentityIncomplete(Exception):
    """The ledger does not yet say who some tickers were: the build refuses rather than key a record by a label."""
    def __init__(self, msg, missing):
        super().__init__(msg)
        self.missing = missing


def facts_path():
    return WORLD / "facts.json"


def facts_file(built):
    """THE FACTS A CUBE WAS BUILT FROM, KEPT UNDER THEIR STAMP (2026-10-14): facts~<built>.json beside facts.json (the builder's newest).
    A reader loads the pair the matrix json names (its facts_built), so a newer facts.json landing minutes before its cube refuses
    nothing: the world a process reads is always one version."""
    return WORLD / ("facts~" + built.replace("-", "").replace(":", "") + ".json")


def sweep_facts(keep):
    """The stamped facts files other than `keep` (names), removed."""
    gone = []
    for p in WORLD.glob("facts~*.json"):
        if p.name not in keep:
            try:
                p.unlink()
                gone.append(p.name)
            except PermissionError:
                pass
    return gone


def load_world(size, set_name=SET):
    """THE WORLD A READER LOADS: (facts, matrix) - the matrix the json names with the facts it was built from (its facts_built); with no
    matrix yet (a cold machine) the newest facts alone, the matrix None."""
    if matrix_json(size, set_name).exists():
        mx = load_matrix(size, set_name)
        return load_facts(mx["facts_built"]), mx
    return load_facts(), None


def matrix_json(size, set_name=SET):
    """The matrix's json: its shape, slots, ids and the name of the cube file holding its cells (`file`)."""
    return WORLD / size / (set_name + ".json")


def sweep_cubes(json_p):
    """The cube files beside the json that it does not name, removed; one a process still maps is refused by Windows and left for the
    next sweep (the live server frees its old world when it loads the new one)."""
    keep = fileio.read_json(json_p).get("file") if json_p.exists() else None
    stem = json_p.stem
    gone = []
    for p in json_p.parent.glob(stem + "*.bin"):
        if p.name != keep and (p.name == stem + ".bin" or p.name.startswith(stem + "~")):
            try:
                p.unlink()
                gone.append(p.name)
            except PermissionError:
                pass
    return gone


def version(size, set_name=SET):
    """The world's version a loader keys its caches on: the matrix json's modification time once one exists (it names its cube and its
    facts: the pair changes only with it), else the newest facts file's."""
    j = matrix_json(size, set_name)
    if j.exists():
        return (0.0, fileio.stat(j).st_mtime)
    f = facts_path()
    return (fileio.stat(f).st_mtime if f.exists() else 0.0, 0.0)


# ---------------------------------------------------------------- the facts ---------------------------------------------------------
def _priced(sessions, root, log):
    """Every ticker's priced sessions in the candle store (the whole-market read, by scope): {ticker (dash form): (session indexes, closes
    $)} - what the identity ledger is asked over, and the split guard's evidence."""
    import candle_store as cstore
    import ingest
    t0 = time.time()
    arch, store = ingest.places(root)[:2]
    cstore.refresh_market("1D", arch, store)
    cal = XT.Calendar.xnys()
    starts = np.array([a for a, _b in XT.stretches(cal, [(d, d) for d in sessions])], dtype=np.int64)   # each session's start: where its 1-day candle begins
    out = {}
    scopes = cstore.scopes("1D", store)
    for i, scope in enumerate(scopes):
        rows = cstore.read_ints("1D", scope, store)
        j = np.searchsorted(starts, rows[:, 0])
        ok = (j < len(starts)) & (starts[np.minimum(j, len(starts) - 1)] == rows[:, 0]) & (rows[:, 5] != cstore.NULL)
        if ok.any():
            out[scope.replace(".", "-")] = (j[ok], rows[ok][:, 5].astype(np.float64) / cstore.SCALES["c"])
        if i % 5000 == 0:
            log(f"  store {i}/{len(scopes)} ({time.time() - t0:.0f}s)")
    log(f"  store read: {len(out)} priced tickers over {len(sessions)} sessions in {time.time() - t0:.0f}s")
    return out


def _earn_moments(ticker, cal):
    """A holder's earnings releases as moments: for each 8-K 2.02 the open of the first session that trades on the news - the session
    after the release when it came after the close (dataset_meta._reaction_anchor), that session when before the open."""
    import dataset_meta as dm
    ef = fact_file(paths.EARN, ticker)
    if not ef.exists():
        return []
    obj = fileio.read_json(ef)
    events = obj.get("events", []) if isinstance(obj, dict) else []
    out = set()
    for ev in events:
        d, amc = dm._reaction_anchor(ev)
        if not d:
            continue
        s, e = XT.stretches(cal, [(d, d)])[0]
        nxt = XT.next_session(cal, e - 1 if amc else s - 1)
        if nxt is not None:
            out.add(int(nxt[0]))
    return sorted(out)


def _runs(flags):
    """[(i, j)] the runs of True in a boolean sequence, each its first and last index."""
    out, start = [], None
    for i, f in enumerate(list(flags) + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i - 1))
            start = None
    return out


def build_facts(root=None, log=print, fetch=None, ident_root=None, fixes=None, progress=None, split_feed=None):
    """THE FACTS BUILD: the identity ledger brought current (identity.sync), the records (identity.records), the splits assigned
    (identity.assign_splits, the price guard on the store's closes), the index's membership by the label on the day, the reference and
    filing facts - each security's facts by moment, written to facts.json atomically. Raises ingest.StoreIncomplete when the store lacks
    sessions its calendar names, IdentityIncomplete when the ledger could not be completed (the next pass asks again)."""
    import dataset_meta as dm
    import identity as idn
    import ingest
    import sp500_universe as spu
    cal = XT.Calendar.xnys()
    sessions = ingest.sessions(root)                                           # complete by construction, or StoreIncomplete
    closes_by = _priced(sessions, root, log)
    priced = {t: ([sessions[int(j)] for j in jx], cl.tolist()) for t, (jx, cl) in closes_by.items()}
    t0 = time.time()
    ledger, id_errors = idn.sync(priced, fetch or ingest.Polygon(), sessions, root=ident_root, progress=progress)
    missing_id = sorted(set(priced) - set(ledger))
    if missing_id:
        raise IdentityIncomplete(f"{len(missing_id)} ticker(s) without an identity (first: {missing_id[:5]}; source errors: {id_errors[:2]})", missing_id)
    at = {d: j for j, d in enumerate(sessions)}

    def close_at(t, d):                                                        # a ticker's close on a session, None when it has none
        jx, cl = closes_by.get(t, (np.empty(0, dtype=np.int64), np.empty(0)))
        k = np.searchsorted(jx, at[d])
        return float(cl[k]) if k < len(jx) and jx[k] == at[d] else None
    fixes = idn.corrections() if fixes is None else fixes
    feed = ingest.split_feed(root) if split_feed is None else split_feed       # THE STORE IS RAW: every split is applied by identity, from the feed the ingest keeps
    records = idn.records(ledger, ratio_of=lambda t, a, b: idn.label_ratio(feed, fixes, t, a, b, close_at(t, a), close_at(t, b)), fixes=fixes)

    def px_ratio(ri, on):                                                      # the guard's evidence: the record's close on the split's session (or the first within five after) over its last before
        if on not in at:
            return None
        j = at[on]
        before = after = None
        for pc in records[ri]["pieces"]:
            lo, hi = at[pc["from"]], at[pc["to"]]
            jx, cl = closes_by.get(pc["ticker"], (np.empty(0, dtype=np.int64), np.empty(0)))
            for k in range(max(lo, j - 5), min(hi, j - 1) + 1):
                p = np.searchsorted(jx, k)
                if p < len(jx) and jx[p] == k and cl[p] > 0 and (before is None or k > before[0]):
                    before = (k, float(cl[p]))
            for k in range(max(lo, j), min(hi, j + 4) + 1):
                p = np.searchsorted(jx, k)
                if p < len(jx) and jx[p] == k and cl[p] > 0 and (after is None or k < after[0]):
                    after = (k, float(cl[p]))
        return (after[1] / before[1]) if (before and after) else None
    idn.assign_splits(records, feed, fixes, px_ratio=px_ratio)
    rej = idn.assign_splits.rejected
    if rej:
        log(f"  {len(rej)} split record(s) the raw prices contradict, NOT applied (first: " + ", ".join(f"{t} {d} x{1 / f:.3g} vs a move of x{r:.3g}" for t, d, f, r in rej[:5]) + ")")
    log(f"identity: {len(priced)} tickers -> {len(records)} securities ({sum(1 for r in records if not r['holder'])} no longer holding their ticker, "
        f"{sum(1 for r in records if len(r['pieces']) > 1)} joined across a rename, {sum(1 for r in records if r['splits'])} with splits) in {time.time() - t0:.0f}s")

    sp = set(spu.universe())                                                   # dash-form, survivorship-free S&P (any member ever)
    meta = spu.members_frame().copy()
    meta["sym"] = meta["Symbol"].str.replace(".", "-", regex=False)
    meta = meta.set_index("sym")
    sp_now = set(meta.index)
    comm = set(COMMODITIES)
    import pandas as pd
    in_sp_by_session = [spu.members_asof(d) for d in pd.to_datetime(sessions)]   # the index's members on each session (frozensets, dash form)
    session_spans = XT.stretches(cal, [(d, d) for d in sessions])              # each session's trading day as moments
    out = []
    missing_ref = 0
    t0 = time.time()
    for n, R in enumerate(sorted(records, key=lambda r: r["id"])):
        t = R["id"]
        label = R["pieces"][-1]["ticker"]
        holder = R["holder"]
        flags = [False] * len(sessions)
        lo_all = hi_all = None
        for pc in R["pieces"]:                                                 # membership is a fact about the LABEL on the day: L3 was in the index as LLL, whoever carries LLL now
            lo, hi = at[pc["from"]], at[pc["to"]]
            jx, _cl = closes_by.get(pc["ticker"], (np.empty(0, dtype=np.int64), np.empty(0)))
            mine = jx[(jx >= lo) & (jx <= hi)]
            if len(mine):
                lo_all = int(mine[0]) if lo_all is None else min(lo_all, int(mine[0]))
                hi_all = int(mine[-1]) if hi_all is None else max(hi_all, int(mine[-1]))
            if pc["ticker"] in sp:
                for j in range(lo, hi + 1):
                    if pc["ticker"] in in_sp_by_session[j]:
                        flags[j] = True
        if lo_all is None:
            continue                                                           # no priced session: no security in the world
        if holder:
            ref = reference.record(label)                                     # what Polygon said, each fact the newest statement of it (2026-10-19)
            if ref is None:
                missing_ref += 1
                ref = {}
        else:                                                                  # a security that no longer holds its ticker: its facts are the ledger's; nothing keyed by the ticker is the holder's
            idf = R.get("facts") or {}
            ref = {"name": idf.get("name"), "type": idf.get("type"), "sic": idf.get("sic"), "cik": idf.get("cik"), "weighted_shares": idf.get("wshares"), "class_shares": idf.get("shares")}
        shares = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
        alive = holder and ref.get("active") is not False                     # THE LIFE IS OPEN TO THE RIGHT WHILE THE LISTING IS ACTIVE (2026-10-13): the reference record's `active` (the newest statement's: the detail endpoint answered - a delisted name's does not; the ingest re-checks an active name every FACTS_REFRESH_DAYS); a holder the store has no statement for is taken as living; a security whose ticker a later one carries has ended
        split_spans = XT.stretches(cal, [(first, first) for first, _f in R["splits"]])
        out.append({"t": t, "holder": holder, "name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
                    "gics": str(meta.at[label, "GICS Sector"]) if (holder and label in sp_now) else None,
                    "kind": "commodity" if (holder and label in comm) else "stock",
                    "shares": float(shares) if shares else None,
                    "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None,
                    "sec": (R.get("facts") or {}).get("figi"),
                    "stretches": [[pc["ticker"], s, e] for pc, (s, e) in zip(R["pieces"], XT.stretches(cal, [(pc["from"], pc["to"]) for pc in R["pieces"]]))],
                    "split_moments": [[s, float(factor)] for (s, _e), (_first, factor) in zip(split_spans, R["splits"]) if factor != 1.0],
                    "sp": [[session_spans[i][0], session_spans[j][1]] for i, j in _runs(flags)],
                    "eps": dm._eps_ttm(label) if holder else None,
                    "earn": _earn_moments(label, cal) if holder else [],
                    "life": [session_spans[lo_all][0], None if alive else session_spans[hi_all][1]]})
        if n % 4000 == 0:
            log(f"  {n}/{len(records)} ({time.time() - t0:.0f}s)")
    import candle_store as cstore
    facts = {"built": time.strftime("%Y-%m-%dT%H:%M:%S"), "through": sessions[-1], "sessions_n": len(sessions),
             "span": [session_spans[0][0], session_spans[-1][1]],              # the stretch of moments the facts cover: the trading days priced in the store
             "from": {"store_changed_at": cstore.market_state("1D", ingest.places(root)[1]).get("changed_at") or 0.0},
             "coverage": {"missing_ref": missing_ref, "splits_rejected": [[t, d, f, r] for t, d, f, r in rej],
                          "shares": sum(1 for r in out if r["shares"] is not None), "type": sum(1 for r in out if r["type"] is not None),
                          "gics": sum(1 for r in out if r["gics"] is not None), "sic": sum(1 for r in out if r["sic"] is not None),
                          "eps": sum(1 for r in out if r["eps"] is not None)},
             "securities": out}
    WORLD.mkdir(parents=True, exist_ok=True)
    tmp = facts_path().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(facts))
    fileio.replace(tmp, facts_path())
    tmp.write_text(json.dumps(facts))
    fileio.replace(tmp, facts_file(facts["built"]))                            # the same facts under their stamp: the pair a cube built from them names
    log(f"wrote {facts_path().name}: {len(out)} securities through {sessions[-1]} (ref missing {missing_ref}, shares {facts['coverage']['shares']}, gics {facts['coverage']['gics']}, eps {facts['coverage']['eps']})")
    return facts


def load_facts(built=None):
    """The newest facts (facts.json), or the facts of a stamp (the ones a cube was built from)."""
    return fileio.read_json(facts_file(built) if built else facts_path())


# ---------------------------------------------------------------- the matrix --------------------------------------------------------
def lay(slot_starts, starts, cols, cube_row, fields=FIELDS):
    """Place a security's candles (columns from the one accessor: start, FIELDS) on the slots: each candle on the slot it begins at. A
    candle beginning at no slot is refused, naming it (the accessor's candles are the cut's slots). Returns (first, last) slot indexes,
    None when there are no candles."""
    if not len(starts):
        return None
    j = np.searchsorted(slot_starts, starts)
    if j.max() >= len(slot_starts) or not np.array_equal(slot_starts[j], starts):
        k = int(np.flatnonzero((j >= len(slot_starts)) | (slot_starts[np.minimum(j, len(slot_starts) - 1)] != starts))[0])
        raise ValueError("a candle beginning at %s lies on no slot of the matrix" % XT.wall(int(starts[k]), True))
    for f_i, f in enumerate(fields):
        cube_row[j, f_i] = cols[f]
    return int(j[0]), int(j[-1])


def cube_inputs(facts):
    """WHAT A CUBE IS LAID FROM, IN THE FACTS (2026-10-19): the facts' span, and each security's id, whether it holds its ticker, its
    tickers over time and its splits - what a read of its candles needs (candles.store_records: the tickers it is asked by, the splits
    applied) and nothing else. Its name, type, share count, sector, filings and memberships lay no cell."""
    return {"span": list(facts["span"]), "securities": [[f["t"], bool(f["holder"]), f["stretches"], f["split_moments"]] for f in facts["securities"]]}


def cube_key(inputs):
    """A CUBE'S KEY: everything it is laid from - its inputs in the facts (cube_inputs), the candle store's state (the moment the whole-market
    pack it reads last changed: candle_store.market_state) and this builder's code. A cube laid from the same key is the same cube."""
    import candle_store
    import hashlib
    return {"inputs": hashlib.sha256(json.dumps(inputs, separators=(",", ":")).encode()).hexdigest(),
            "store": candle_store.market_state("1D").get("changed_at"), "code": hashlib.sha256(HERE.read_bytes()).hexdigest()}


def build_matrix(size="1D", set_name=SET, parts=EVERY_PART, log=print, progress=None):
    """THE MATRIX BUILD: every security of the newest facts at `size` over the facts' span, each read through the one accessor and laid on
    the slots of the one cut; written as the cube and its json, atomically, the json last (a loader pairs them by the json's shape and the
    facts it names). A CUBE IS LAID FROM ITS OWN INPUTS (2026-10-19, after one afternoon's reference re-check laid the 3 GB cube four times
    over share counts no cell holds): the json keeps the cube's key (cube_key); newer facts whose key is the cube's on disk are paired with
    that cube - a new json naming them and the same cube file - and nothing is laid."""
    import candles
    import dataset_query as dq
    cal = XT.Calendar.xnys()
    facts = load_facts()
    inputs = cube_inputs(facts)
    key = cube_key(inputs)
    json_p = matrix_json(size, set_name)
    cur = fileio.read_json(json_p) if json_p.exists() else None
    if cur is not None and cur.get("laid_from") == key and (json_p.parent / cur["file"]).exists():
        tmp_j = json_p.with_suffix(".json.tmp")
        tmp_j.write_text(json.dumps(dict(cur, facts_built=facts["built"], paired=time.strftime("%Y-%m-%dT%H:%M:%S"))))
        fileio.replace(tmp_j, json_p)
        log(f"the matrix of {set_name} at {size}: laid from the same inputs ({cur['file']}, laid {cur['built']}) - paired with the facts of {facts['built']}")
        return {"securities": len(cur["ids"]), "slots": len(cur["starts"]), "bytes": 0, "paired": cur["file"]}
    ident = dq.identity_of(inputs)                                             # read through the inputs it is laid from, never the world now loaded (2026-10-16: a security listed since was unknown to it)
    secs = facts["securities"]
    a, b = facts["span"]
    slots = XT.slots(cal, a, b, size, parts)
    slot_starts = np.array([s for s, _e in slots], dtype=np.int64)
    slot_ends = np.array([e for _s, e in slots], dtype=np.int64)
    n, m = len(secs), len(slots)
    log(f"the matrix of {set_name} at {size}: {n} securities x {m} slots ({XT.wall(a)} .. {XT.wall(b)})")
    cube = np.full((n, m, len(FIELDS)), np.nan, dtype=np.float64)
    first = np.full(n, -1, dtype=np.int64)
    last = np.full(n, -1, dtype=np.int64)
    t_start = time.time()
    for i, f in enumerate(secs):
        cols = candles.rows(f["t"], size, a, b, parts, False, False, world=ident)
        fl = lay(slot_starts, cols["start"], cols, cube[i])
        if fl is not None:
            first[i], last[i] = fl
        if i % 2000 == 0:
            log(f"  {i}/{n} ({time.time() - t_start:.0f}s)")
            if progress is not None:
                progress(i, n)
    keep = first >= 0
    ids_kept = [f["t"] for f, k in zip(secs, keep) if k]
    cube = np.ascontiguousarray(cube[keep])
    first, last = first[keep], last[keep]
    json_p.parent.mkdir(parents=True, exist_ok=True)
    built = time.strftime("%Y-%m-%dT%H:%M:%S")
    cube_p = json_p.parent / (set_name + "~" + built.replace("-", "").replace(":", "") + ".bin")   # A NEW FILE EACH BUILD: nothing maps it yet, so its name is its own; the json names it
    tmp_b, tmp_j = cube_p.with_suffix(".bin.tmp"), json_p.with_suffix(".json.tmp")
    cube.tofile(tmp_b)
    fileio.replace(tmp_b, cube_p)
    tmp_j.write_text(json.dumps({"size": size, "set": set_name, "parts": list(parts), "shape": list(cube.shape), "ids": ids_kept,
                                 "starts": slot_starts.tolist(), "ends": slot_ends.tolist(), "first": first.tolist(), "last": last.tolist(),
                                 "file": cube_p.name, "facts_built": facts["built"], "built": built, "laid_from": key}))
    fileio.replace(tmp_j, json_p)                                               # the json is read whole, never mapped: replaced under its readers
    gone = sweep_cubes(json_p)
    log(f"wrote {json_p.parent.name}/{cube_p.name} ({cube.nbytes / 1e9:.2f} GB: {len(ids_kept)} securities x {m} slots) in {time.time() - t_start:.0f}s" + (f"; swept {', '.join(gone)}" if gone else ""))
    return {"securities": len(ids_kept), "slots": m, "bytes": cube.nbytes}


def load_matrix(size, set_name=SET):
    """The kept matrix: its json and the cube memory-mapped (read only). {size, set, ids, row (id -> row), starts, ends, first, last, cube,
    facts_built, built}."""
    json_p = matrix_json(size, set_name)
    j = fileio.read_json(json_p)
    try:
        cube = np.memmap(json_p.parent / j["file"], dtype=np.float64, mode="r", shape=tuple(j["shape"]))
    except FileNotFoundError:                                                   # a build landed between the json read and the map, and swept the cube the old json named: the new json's cube
        j = fileio.read_json(json_p)
        cube = np.memmap(json_p.parent / j["file"], dtype=np.float64, mode="r", shape=tuple(j["shape"]))
    return {"size": j["size"], "set": j["set"], "ids": j["ids"], "row": {t: i for i, t in enumerate(j["ids"])},
            "starts": np.array(j["starts"], dtype=np.int64), "ends": np.array(j["ends"], dtype=np.int64),
            "first": np.array(j["first"], dtype=np.int64), "last": np.array(j["last"], dtype=np.int64),
            "cube": cube, "facts_built": j["facts_built"], "built": j["built"]}


# ---------------------------------------------------------------- A SET AT A SIZE OVER A STRETCH (the world program's step 2, 2026-10-13)
from memo import Memo

KEPT_BUDGET = 2 * 1024 ** 3                              # bytes of the matrices kept in memory (a view's cube is the kept cube's, never counted)
_KEPT = Memo(budget=KEPT_BUDGET, weigh=lambda M: M.nbytes)   # the matrices built or viewed so far, newest last: key -> Matrix (A VALUE KEPT IN MEMORY, memo.py: the request threads share it; A MEMO OF ARRAYS IS BOUNDED BY THEIR BYTES ALONE - a count evicted a stack's own matrices)


class Matrix:
    """A SET AT A SIZE OVER A STRETCH [a, b): the set's securities (members on any trading day the stretch touches, or the names asked)
    x THE SLOTS OF THE ONE CUT over it - each cell what the one accessor returns (real units, every known split applied; NaN = no
    candle); `member` (name x slot: in the set on the slot's trading day - the S&P stretches, the liquidity floor, a curated list, the
    one membership dq.umask decides, read by the trading day each slot lies in; a named list: the security's own cells); `kept` (each
    slot's trading day as an index into the kept 1D matrix). The world set at the kept size is a VIEW of the kept cube (no copy), and so
    is any ask the universes' cube at its size holds whole (2026-11-03: `cols` its slots among the cube's); any other (set, size, stretch)
    is built through the accessor and kept in memory. A measure reads `vals(field, j0, j1)`: name x
    slot, NaN outside the matrix and, masked, outside membership - the same read at every size."""

    def __init__(self, kind, floor, size, parts, a, b, ids, starts, ends, fields, cube, rows, off, member, kept, view, cols=None):
        self.kind, self.floor, self.size, self.parts, self.a, self.b = kind, floor, size, parts, a, b
        self.ids, self.row = ids, {t: i for i, t in enumerate(ids)}
        self.starts, self.ends, self.fields = starts, ends, fields
        self._cube, self._rows, self._off, self._cols = cube, rows, off, cols   # cols: each slot's index in the cube (a view of the universes' cube: its slots among the cube's); None: the slots off .. off + m
        self.member, self.kept, self.view = member, kept, view

    @property
    def n(self):
        return len(self.ids)

    @property
    def m(self):
        return len(self.starts)

    def slots(self, a, b):
        """THE SLOTS A MEASURE READS over [a, b): begun at or after a and ENDED by b - a candle is a fact once it has ended, so a stretch
        ending inside a candle does not hold it - and, when b lies inside the slot under way at the clock (its end ahead of now), that
        slot too: what it holds so far (the feed's tail, the live row). (j0, j1)."""
        a, b = int(a), int(b)
        j0 = int(np.searchsorted(self.starts, a, side="left"))
        j1 = int(np.searchsorted(self.ends, b, side="right"))
        if j1 < self.m and self.starts[j1] < b:
            j1 += 1                                                             # the candle the stretch ends in, as it stands there (built cut at b: world.matrix splits a stretch at that candle's start)
        return j0, max(j0, j1)

    def before(self, t):
        """The index of the last slot ended by the moment t (or the one under way at the clock that t lies in): the candle a measure as
        of t stands on; -1 before the first."""
        return self.slots(int(self.starts[0]) if self.m else 0, int(t))[1] - 1

    def vals(self, field, j0, j1, masked=True):
        """name x slot over [j0, j1) in real units: NaN where no candle, outside the matrix, and - masked - outside membership."""
        fi = self.fields.index(field)
        out = np.full((self.n, max(0, j1 - j0)), np.nan)
        s, e = max(0, j0), min(self.m, j1)
        if e > s:
            if self._cols is not None:
                blk = self._cube[self._rows[:, None], self._cols[None, s:e], fi]
            else:
                blk = self._cube[:, self._off + s:self._off + e, fi] if self._rows is None else self._cube[self._rows, self._off + s:self._off + e, fi]
            blk = np.array(blk, dtype=np.float64)
            if masked:
                blk = np.where(self.member[:, s:e], blk, np.nan)
            out[:, s - j0:e - j0] = blk
        return out

    def col(self, field, j, masked=True):
        return self.vals(field, j, j + 1, masked)[:, 0]

    @property
    def nbytes(self):
        """What the matrix holds in memory: its cube when built (a view's is the kept cube's), its own arrays, its names' index."""
        own = sum(int(x.nbytes) for x in (self.starts, self.ends, self.member, self.kept, self._rows, self._cols) if isinstance(x, np.ndarray))
        return own + (0 if self.view else int(self._cube.nbytes)) + sys.getsizeof(self.ids) + sys.getsizeof(self.row)


class Joined(Matrix):
    """A MATRIX OVER A STRETCH REACHING PAST THE KEPT CUBE'S END, read as one (2026-10-13, after the live row rebuilt a set's whole
    stretch through the accessor on every tick): `left` the settled stretch up to the kept end (kept under its own key - a view at the
    kept size, built once at any other), `right` the stretch from there to the ask's end (the slot under way: built for the ask, the
    feed's tail). The names are the settled stretch's; a name the tail lacks reads NaN there, one the settled stretch lacks is not in the
    set then. Nothing is copied but the slot arrays and the membership."""

    def __init__(self, left, right):
        self.left, self.right = left, right
        self.kind, self.floor, self.size, self.parts, self.a, self.b = left.kind, left.floor, left.size, left.parts, left.a, right.b
        self.ids, self.row, self.fields = list(left.ids), dict(left.row), left.fields
        self.starts = np.concatenate([np.asarray(left.starts, dtype=np.int64), np.asarray(right.starts, dtype=np.int64)])
        self.ends = np.concatenate([np.asarray(left.ends, dtype=np.int64), np.asarray(right.ends, dtype=np.int64)])
        self.kept = np.concatenate([np.asarray(left.kept, dtype=np.int64), np.asarray(right.kept, dtype=np.int64)])
        self._rmap = np.array([right.row.get(t, -1) for t in self.ids], dtype=np.int64)   # each name's row in the tail (-1: none)
        has = self._rmap >= 0
        mem_r = np.zeros((len(self.ids), right.m), dtype=bool)
        if right.m:
            mem_r[has] = right.member[self._rmap[has]]
        self.member = np.concatenate([left.member, mem_r], axis=1)
        self._cube, self._rows, self._off, self.view = None, None, 0, False

    def vals(self, field, j0, j1, masked=True):
        n, m1 = len(self.ids), self.left.m
        out = np.full((n, max(0, j1 - j0)), np.nan)
        if j0 < m1 and j1 > j0:
            L = self.left.vals(field, j0, min(j1, m1), masked)
            out[:, :L.shape[1]] = L
        if j1 > m1 and j1 > j0:
            lo = max(j0, m1)
            R = self.right.vals(field, lo - m1, j1 - m1, masked)
            has = self._rmap >= 0
            out[has, lo - j0:] = R[self._rmap[has]]
        return out

    @property
    def nbytes(self):
        return 0                                                  # its pieces are the ones kept


def hand(ids, starts, ends, cols, member, size="1D"):
    """A WORLD OF HAND-MADE CANDLES (2026-11-01, the gate red on bbe7ca4: six rigs each wrote their own copy of the matrix - one lacked the
    names' index the table reads, most answered every stretch with their whole history - and passed or failed by the clock): the maker
    world.matrix is, (ds, kind, floor, size, a, b, parts) -> a Matrix of the slots begun in [a, b), over arrays a rig writes (cols: field
    -> name x slot; member: name x slot). The one class for the server and the rigs: a rig's world cannot lack what the server's has, nor
    answer a stretch it was not asked."""
    ids, fields = list(ids), list(cols)
    starts, ends = np.asarray(starts, dtype=np.int64), np.asarray(ends, dtype=np.int64)
    cube = np.stack([np.asarray(cols[f], dtype=np.float64) for f in fields], axis=2)
    member = np.asarray(member, dtype=bool)

    def make(ds, kind, floor, size_, a, b, parts, ids_=None, flow=False):
        if size_ != size:
            raise ValueError("a hand world of %s candles asked for %s candles" % (size, size_))
        j0, j1 = int(np.searchsorted(starts, int(a), side="left")), int(np.searchsorted(starts, int(b), side="left"))
        return Matrix(kind, floor, size, parts, int(a), int(b), list(ids), starts[j0:j1], ends[j0:j1], fields, cube, None, j0, member[:, j0:j1],
                      np.zeros(j1 - j0, dtype=np.int64), True)
    return make


def members_of(ds, kind, floor):
    """THE SET'S MEMBERSHIP OVER THE KEPT TRADING DAYS, one fact computed once per (set, floor) in a world: records x kept days, True
    where the record is in the set on the day (dq.umask over the record's own window, False outside it) - what every matrix, fit and
    member ask slices (before, each walked all 24,772 records through umask again: 0.6-1.3 s an ask). Kept in the world's own cache: a
    rebuilt dataset or a world as of another close starts empty."""
    import dataset_query as dq
    key = (kind, float(floor))
    cache = dq._cache(ds, "membership")
    hit = cache.get(key)
    if hit is None and "_full" in ds:                                        # THE WORLD AS OF A MOMENT IS A VIEW (2026-10-29): its membership is the one world's over the slots closed by the moment, the records listed by then - a day's membership is that day's fact
        hit = cache[key] = members_of(ds["_full"], kind, floor)[:, :ds["_H"] + 1][ds["_born"]]
    if hit is None:
        mx = ds["matrix"]
        hit = np.zeros((len(ds["recs"]), len(mx["starts"])), dtype=bool)
        import derivations as _dv
        for i, m in enumerate(ds["recs"]):
            if i % 2000 == 0:
                _dv.check()                                                      # a cancelled ask stops inside the membership's first build too
            if m.get("row") is not None and m["last"] >= m["first"]:
                hit[i, m["first"]:m["last"] + 1] = dq.umask(ds, m, kind, floor)
        cache[key] = hit
    return hit


def _own_full(ds, m):
    """A named record's own cells over every kept trading day (a named list: the security's own cells, member or not)."""
    mx = ds["matrix"]
    full = np.zeros(len(mx["starts"]), dtype=bool)
    if m.get("row") is None:
        return full
    full[m["first"]:m["last"] + 1] = True
    return full


# ---------------------------------------------------------------- THE UNIVERSES' CUBE AT A SIZE (the market-wide table at every size, 2026-11-03)
UNIVERSES_SET = "@universes"                             # the cube of every security a universe ever held (dataset_query.UNIVERSES), at a size the page asked
ROOM = 8                                                 # a cube is laid with room for an eighth more names than the universes hold: a name that joins later takes a free row
JSON_EVERY = 60.0                                        # seconds between the json writes along a lay (the names laid so far serve); a rig sets it to 0
_CUBES = {}                                              # size -> (its json's mtime, the cube loaded): A VALUE KEPT IN MEMORY, the request threads share it
_CUBES_LOCK = threading.Lock()
_WANTED = set()                                          # the sizes this process has marked wanted (the marker touched once)


def cube_json(size):
    """The universes' cube's json at `size`: its names, which of them are laid whole, its slots, its reach, the cube file it names."""
    return WORLD / str(size) / (UNIVERSES_SET + ".json")


def universe_names(ds):
    """THE NAMES THE UNIVERSES EVER HELD: every record in one of the treemap's universes (dataset_query.UNIVERSES) on any kept trading day,
    in the kept matrix's row order - the rows of the universes' cube at every size."""
    import dataset_query as dq
    on = np.zeros(len(ds["recs"]), dtype=bool)
    for kind in dq.UNIVERSES:
        on |= members_of(ds, kind, dq.FLOOR).any(axis=1)
    return [m["t"] for m, k in zip(ds["recs"], on) if k]


def cube(size):
    """THE UNIVERSES' CUBE AT `size` AS IT STANDS ON DISK, or None: {names (its rows, in order), row, laid (name -> the hash of the inputs its
    row was laid from: the rows whose cells are whole), starts / ends (its slots: the one cut over every part of the trading day, from the
    facts' start through the calendar's end when it was laid), reach (the moment through which its cells are laid), cube (memory-mapped,
    read only - a row not in `laid` and a cell past `reach` are never read), fix_seq, laid_from, file, built}. Loaded again when its json
    changed (keep_cube writes the cells in place and the json last)."""
    j = cube_json(size)
    try:
        mt = fileio.stat(j).st_mtime
    except FileNotFoundError:
        return None
    with _CUBES_LOCK:
        hit = _CUBES.get(str(size))
    if hit is not None and hit[0] == mt:
        return hit[1]
    d = fileio.read_json(j)
    mm = np.memmap(j.parent / d["file"], dtype=np.float64, mode="r", shape=tuple(d["shape"]))
    c = {"size": d["size"], "names": d["names"], "row": {t: i for i, t in enumerate(d["names"])}, "laid": d["laid"],
         "starts": np.array(d["starts"], dtype=np.int64), "ends": np.array(d["ends"], dtype=np.int64), "reach": int(d["reach"]),
         "cube": mm, "fix_seq": d["fix_seq"], "laid_from": d["laid_from"], "file": d["file"], "built": d["built"], "facts_built": d["facts_built"]}
    with _CUBES_LOCK:
        _CUBES[str(size)] = (mt, c)
    return c


def cube_serves(C, names, starts, b):
    """The rows and slot indexes of the universes' cube that answer an ask, or None: every name asked laid whole in it, the stretch inside
    its reach, every slot asked one of its slots (an ask's parts are cut as the cube's every part is: its slots are among the cube's)."""
    if C is None or int(b) > C["reach"] or not len(starts):
        return None
    rows = []
    for t in names:
        r = C["row"].get(t)
        if r is None or t not in C["laid"]:
            return None
        rows.append(r)
    cs_ = C["starts"]
    if not len(cs_):
        return None
    j = np.searchsorted(cs_, starts)
    if j[-1] >= len(cs_) or not np.array_equal(cs_[j], starts):
        return None
    return np.array(rows, dtype=np.int64), j


def want(size):
    """A CUBE ASKED FOR: a reader's ask at a size with no universes' cube marks the size wanted (WORLD/<size>/@universes.wanted); the data
    refresh lays it (bring_up_cubes). A proving server - the frozen world: the suite's, the gate's, the standing server - marks nothing
    (2026-11-03: the gate's steps had live laying a 15-minute cube of 32 GB no one asked for); the candle under way, built for the ask by
    design, is no want either (world.matrix asks only for a settled stretch). Touched once per process."""
    if XT.frozen() or str(size) in _WANTED:
        return
    _WANTED.add(str(size))
    try:
        p = cube_json(size).with_suffix(".wanted")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    except OSError:
        pass


def _inputs_of(facts):
    """Each security's own inputs to its cells (cube_inputs' per-security form: whether it holds its ticker, its tickers over time, its
    splits), hashed: name -> hash. A row whose hash moved is laid again."""
    return {f["t"]: hashlib.sha256(json.dumps([bool(f["holder"]), f["stretches"], f["split_moments"]], separators=(",", ":")).encode()).hexdigest()
            for f in facts["securities"]}


def _scopes_of(facts):
    """The store's scopes (the tickers a security's candles are filed under) -> the names that carried them."""
    out = {}
    for f in facts["securities"]:
        for st in f["stretches"]:
            out.setdefault(str(st[0]).replace("-", "."), set()).add(f["t"])
    return out


def keep_cube(size, log=print):
    """THE UNIVERSES' CUBE AT A SIZE, KEPT CURRENT (2026-11-03: the market-wide table at every candle size - a lifelong cluster's line at
    a size other than the kept matrix's read its members file by file, minutes a stack). Laid once over the slots of the one cut from the
    facts' start through the calendar's end (every part of the trading day; an ask's parts are among them), one row per name the universes
    ever held (universe_names) with room for names that join; then CONTINUED IN PLACE at every call, the json last: the slots settled since
    its reach laid for every laid row (the store's candles final through candles.settled_through); a name whose inputs changed (a split, a
    ticker's stretch) or whose candles the store rewrote since (candle_store.fixes_since its fix_seq) laid again whole; a name the universes
    took in laid in a free row. Laid anew - a new file, the old swept once no process maps it - when this builder's code changed, the
    calendar's slots over the new stretch differ from the cube's (a changed holiday), the store's reach passed its last slot or its rows are
    full. The lay reads through the accessor as any reader does - the archive asked for what it lacks (the data worker's own pass is where
    fetching belongs) - and a name whose settled sessions the archive still lacks after asking is not laid (candles.lacking) and read again
    next time; a reader reads it through the accessor until it is. A new lay takes the names the cube on disk held first and the ones it
    lacked last, so the json written along the way serves the old cube's names within its first minute. A row is written whole before its name is listed as laid, so a reader
    never reads a half-laid row; a row laid again over a correction is rewritten under its readers (the correction's new cells beside the
    old for a moment). The json is written every minute along the way: the names laid so far serve, and in a continuation the reach stays
    the old one until every laid row is continued; A NEW LAY OVER A CUBE ON DISK SERVES THAT CUBE UNTIL THE NEW ONE HOLDS EVERY NAME IT HAD
    LAID (2026-11-03: the first minute's json of a relay named 65 names, and the stack's lines were built per ask for the forty minutes the
    other 2,000 took - a name's file is first brought up to the new session, a second apiece). Returns {laid, again, continued, lacking,
    reach, why} - `why` the reason for a new lay, None when continued."""
    import candles
    import candle_store as cs
    import dataset_query as dq
    size = str(size)
    ds = dq._load()
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    cal = XT.Calendar.xnys()
    facts = load_facts(ds["built"])
    inputs = _inputs_of(facts)
    scopes = _scopes_of(facts)
    names = universe_names(ds)
    code = hashlib.sha256(HERE.read_bytes()).hexdigest()
    final = candles.settled_through() * 1_000_000
    fix_seq = cs.fix_seq()
    j = cube_json(size)
    j.parent.mkdir(parents=True, exist_ok=True)
    a0 = int(mx["starts"][0])
    with fileio.FileLock(j.with_suffix(".lock")):
        C = cube(size)
        why = None
        if C is None:
            why = "no cube yet"
        elif C["laid_from"]["code"] != code:
            why = "the builder changed"
        elif final > int(C["ends"][-1]):
            why = "the store's reach passed its last slot"
        elif len([t for t in names if t not in C["row"]]) > C["cube"].shape[0] - len(C["names"]):
            why = "its rows are full"
        else:
            k0 = int(np.searchsorted(C["starts"], C["reach"], side="left"))
            sl = XT.slots(cal, C["reach"], final, size, EVERY_PART)
            if [s for s, _e in sl] != C["starts"][k0:k0 + len(sl)].tolist() or [e for _s, e in sl] != C["ends"][k0:k0 + len(sl)].tolist():
                why = "the calendar's slots moved"
        if why is not None:
            span_end = XT.horizon(cal)                                       # through the calendar's end: room for every slot it knows
            sl = XT.slots(cal, a0, span_end, size, EVERY_PART)
            starts = np.array([s for s, _e in sl], dtype=np.int64)
            ends = np.array([e for _s, e in sl], dtype=np.int64)
            cap = len(names) + max(64, len(names) // ROOM)
            built = time.strftime("%Y-%m-%dT%H:%M:%S")
            file = j.parent / (UNIVERSES_SET + "~" + built.replace("-", "").replace(":", "") + ".bin")
            n_ = 0
            while file.exists():                                              # A NEW FILE EACH LAY: nothing maps it yet, so its name is its own (two lays in a second: the second named apart)
                n_ += 1
                file = file.with_name(file.stem.split("-")[0] + "-%d.bin" % n_)
            mm = np.memmap(file, dtype=np.float64, mode="w+", shape=(cap, len(starts), len(FIELDS)))   # its rows cost their bytes as they are laid
            state = {"size": size, "set": UNIVERSES_SET, "parts": list(EVERY_PART), "shape": [cap, len(starts), len(FIELDS)], "names": [], "laid": {},
                     "starts": starts.tolist(), "ends": ends.tolist(), "reach": a0, "file": file.name, "built": built, "fix_seq": fix_seq,
                     "laid_from": {"code": code}, "facts_built": facts["built"]}
            again = set(names)
            log(f"the universes' cube at {size}: {why} - laying {len(names)} names x {len(starts)} slots ({XT.wall(a0)} .. {XT.wall(span_end)}), room for {cap - len(names)} more")
        else:
            starts, ends = C["starts"], C["ends"]
            mm = np.memmap(j.parent / C["file"], dtype=np.float64, mode="r+", shape=C["cube"].shape)
            state = {"size": size, "set": UNIVERSES_SET, "parts": list(EVERY_PART), "shape": list(C["cube"].shape), "names": list(C["names"]), "laid": dict(C["laid"]),
                     "starts": starts.tolist(), "ends": ends.tolist(), "reach": C["reach"], "file": C["file"], "built": C["built"], "fix_seq": fix_seq,
                     "laid_from": {"code": code}, "facts_built": facts["built"]}
            fixed = set()
            for fx in cs.fixes_since(C["fix_seq"]):
                fixed |= scopes.get(str(fx.get("scope")), set())
            again = {t for t in names if t not in C["laid"] or C["laid"][t] != inputs.get(t) or t in fixed}
        for t in names:
            if t not in state["names"]:
                state["names"].append(t)
        row_of = {t: i for i, t in enumerate(state["names"])}
        old_reach = int(state["reach"])
        reach = int(ends[np.searchsorted(ends, final, side="right") - 1]) if final >= int(ends[0]) else a0   # the end of the last slot ended by the store's final moment
        done = {"laid": 0, "again": 0, "continued": 0, "lacking": 0, "reach": reach, "why": why}
        prev = C["laid"] if C is not None else {}
        order = ([t for t in names if t in again and t in prev] + [t for t in names if t in again and t not in prev]   # the rows laid whole: the ones the cube on disk held first (their files exist: seconds), the ones it lacked last (the archive asked)
                 + ([t for t in names if t not in again] if reach > old_reach else []))
        pending = set(again)                                                  # the rows not yet laid whole in this call: not listed laid in a json written along the way
        t_start = t_json = time.time()
        for k, t in enumerate(order):
            whole = t in again
            lo = a0 if whole else old_reach
            jlo, jhi = int(np.searchsorted(starts, lo, side="left")), int(np.searchsorted(ends, reach, side="right"))
            if jhi <= jlo:
                if whole:
                    state["laid"][t] = inputs[t]                            # nothing settled yet to lay: whole by construction
                continue
            with candles.lacking() as q:
                cols = candles.rows(t, size, lo, reach, EVERY_PART, False, False, world=ds)
            if q.lacked:
                done["lacking"] += 1
                state["laid"].pop(t, None)                                  # read through the accessor until the archive holds it whole
                pending.discard(t)
                continue
            r = row_of[t]
            on = (cols["start"] >= starts[jlo]) & (cols["start"] <= starts[jhi - 1])   # the accessor answers every candle overlapping [lo, reach); the cube holds those begun in it
            if not on.all():
                cols = {kk: v[on] for kk, v in cols.items()}
            block = np.full((jhi - jlo, len(FIELDS)), np.nan)
            lay(starts[jlo:jhi], cols["start"], cols, block)
            mm[r, jlo:jhi, :] = block
            if whole:
                mm[r, jhi:, :] = np.nan
                done["again" if (why is None and C is not None and t in C["laid"]) else "laid"] += 1
                state["laid"][t] = inputs[t]
                pending.discard(t)
            else:
                done["continued"] += 1
            held = why is not None and C is not None and not set(C["laid"]) <= set(state["laid"])   # a new lay over a cube on disk: that cube serves until this one holds every name it had laid
            if time.time() - t_json > JSON_EVERY and not held:              # a long lay: the names laid so far serve - whole rows through the new reach, continued rows through the old one until all are
                mm.flush()
                fileio.write_json(j, dict(state, laid={t_: h_ for t_, h_ in state["laid"].items() if t_ not in pending}, reach=reach if why is not None else old_reach))
                t_json = time.time()
                log(f"  {k + 1}/{len(order)} ({time.time() - t_start:.0f}s)")
        mm.flush()
        del mm
        state["reach"] = reach
        state["brought"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        fileio.write_json(j, state)
        if why is not None:
            gone = sweep_cubes(j)
            if gone:
                log(f"  swept {', '.join(gone)}")
    return done


def bring_up_cubes(log=print):
    """EVERY UNIVERSES' CUBE ON DISK OR WANTED, KEPT CURRENT (the data refresh, once the world stands): each size under WORLD with a cube json
    or a wanted marker, keep_cube'd in turn; a wanted marker is removed once its cube stands. A failure is logged and the next size taken."""
    out = {}
    if not WORLD.exists():
        return out
    for d in sorted(p for p in WORLD.iterdir() if p.is_dir()):
        j = d / (UNIVERSES_SET + ".json")
        w = j.with_suffix(".wanted")
        if not (j.exists() or w.exists()):
            continue
        t0 = time.time()
        try:
            r = keep_cube(d.name, log=log)
            out[d.name] = r
            log(f"the universes' cube at {d.name}: {r['laid']} laid, {r['again']} laid again, {r['continued']} continued, {r['lacking']} lacking, through {XT.wall(r['reach'])} in {time.time() - t0:.0f}s")
            if w.exists():
                w.unlink()
        except Exception as ex:
            out[d.name] = {"error": str(ex)[:200]}
            log(f"the universes' cube at {d.name}: {type(ex).__name__}: {str(ex)[:160]}")
    return out


def fit(ds, kind, floor, size, a, b, parts, ids=None):
    """What the matrix of the set at `size` over [a, b) would be, without building it: (names, slots, bytes, view) - the names in the set
    on any trading day the stretch touches, the slots of the one cut, the cube's bytes (a view of the kept cube costs none). `ds`: the
    world it is laid from (dataset_query._load(), the world as it stands; world_at(t), the world as known at a moment), handed in by the
    reader that owns the moment (2026-10-26)."""
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    a, b = int(a), int(b)
    k0 = min(int(np.searchsorted(mx["ends"], a, side="right")), len(mx["starts"]) - 1)
    k1 = max(k0 + 1, int(np.searchsorted(mx["starts"], b, side="left")))
    n = len([t for t in ids if t in ds["by_t"]]) if ids is not None else int(members_of(ds, kind, floor)[:, k0:k1].any(axis=1).sum())   # the names in the set on any trading day the stretch touches
    if size == mx["size"]:
        return n, k1 - k0, 0, True
    m = XT.count(XT.Calendar.xnys(), a, b, size, parts)
    C = cube(size)                                                             # the universes' cube at this size holding every name whole: a view (the slots' identity the matrix checks itself)
    if C is not None and b <= C["reach"]:
        names = [t for t in ids if t in ds["by_t"]] if ids is not None else [ds["recs"][i]["t"] for i in np.flatnonzero(members_of(ds, kind, floor)[:, k0:k1].any(axis=1))]
        if all(t in C["laid"] for t in names):
            return n, m, 0, True
    return n, m, n * m * len(FIELDS) * 8, False


def matrix(ds, kind, floor, size, a, b, parts, ids=None, flow=False):
    """THE MATRIX OF A SET AT A SIZE OVER [a, b) (moments, nanoseconds), LAID FROM THE WORLD `ds` (dataset_query._load(), the world as
    it stands, or world_at(t), the world as known at a moment - handed in by the reader that owns the moment, never fetched here;
    2026-10-26): `kind` / `floor` the set (dq.umask's universes: sp500, sp500macro, expanded, world, full) or `ids` a named list (the
    watchlist, a benchmark - their own cells, member or not); `parts` the parts of the trading day the candles lie in; `flow`: with each
    candle's money-flow volume and its lit volume (the accessor's flow columns). The kept size: a view of the kept cube; another size whose
    universes' cube holds every name asked whole over the stretch: a view of that cube (2026-11-03, a stretch reaching past its reach read
    as one with the rest built); any other: built through the accessor (settled candles) and kept in memory, keyed by the world's own
    identity - and the size marked wanted (want: the data refresh lays its cube)."""
    import candles
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    a, b = int(a), int(b)
    final = candles.settled_through() * 1_000_000                               # the moment through which the store's candles are final
    stamp = None
    if b > final:                                                               # THE WORLD AS ITS DATA REACHES (2026-11-01): past that moment the stretch is what the market's data reaches by b (candles.known_by) - a candle nothing of which has come is not laid - kept by the reply it was read from
        reach, stamp = candles.known_by(b)
        b = max(a, reach)
    kept_end = int(mx["ends"][-1])
    s_end = XT.slot_at(XT.Calendar.xnys(), b - 1, size, parts)
    if s_end is not None and a < s_end[0] and s_end[0] < b < s_end[1]:          # THE CANDLE THE STRETCH ENDS IN, AS IT STANDS THERE (2026-10-14): the whole candles before it kept under their own key, that one built for the ask through the accessor (cut at b - a past moment, or the clock: the live row)
        return Joined(matrix(ds, kind, floor, size, a, s_end[0], parts, ids, flow), matrix(ds, kind, floor, size, s_end[0], b, parts, ids, flow))
    kept_end = int(mx["ends"][-1])
    if a < kept_end < b:                                                        # a stretch reaching past the kept cube's end: the settled stretch kept under its own key, the tail built for the ask - read as one (Joined)
        return Joined(matrix(ds, kind, floor, size, a, kept_end, parts, ids, flow), matrix(ds, kind, floor, size, kept_end, b, parts, ids, flow))
    s_fin = XT.slot_at(XT.Calendar.xnys(), final, size, parts)
    first_open = int(s_fin[0]) if s_fin is not None and s_fin[0] < final else final   # the first candle the store can still write begins at the start of the slot holding that moment, or at it between slots
    if a < first_open < b:                                                      # the final candles kept under their own key, the rest built for the ask - read as one (Joined)
        return Joined(matrix(ds, kind, floor, size, a, first_open, parts, ids, flow), matrix(ds, kind, floor, size, first_open, b, parts, ids, flow))
    key = (kind, float(floor), size, tuple(parts), a, b, tuple(ids) if ids is not None else None, bool(flow), ds["mtime"], stamp)   # the reply the candles the store can still write were read from
    hit = _KEPT.get(key)
    if hit is not None:
        return hit
    cal = XT.Calendar.xnys()
    v0 = int(np.searchsorted(mx["ends"], a, side="right"))                        # the kept trading days the stretch holds: the first ending after a ..
    v1 = int(np.searchsorted(mx["starts"], b, side="left"))                       # .. up to the first starting at or after b - none when the stretch begins no slot (AN EMPTY STRETCH IS AN EMPTY MATRIX, 2026-11-03: [t, t) at a day's end, a stretch inside a gap)
    k0 = min(v0, len(mx["starts"]) - 1)                                           # the days whose membership stands for the stretch: at least one (a stretch past them all: the last kept day stands for the days the facts do not hold yet)
    k1 = max(k0 + 1, v1)
    if ids is None:                                                             # the set: the records in it on any trading day the stretch touches, their membership per day sliced from the one fact
        MB = members_of(ds, kind, floor)[:, k0:k1]
        keep = np.nonzero(MB.any(axis=1))[0]
        recs = [ds["recs"][i] for i in keep]
        member1 = np.ascontiguousarray(MB[keep]).reshape(len(recs), k1 - k0)
    else:                                                                       # a named list: each security's own cells, member or not
        recs = [ds["by_t"][t] for t in ids if t in ds["by_t"]]
        member1 = np.array([_own_full(ds, m)[k0:k1] for m in recs], dtype=bool).reshape(len(recs), k1 - k0)
    names = [m["t"] for m in recs]
    C = cube(size) if not flow else None                                       # THE UNIVERSES' CUBE AT THIS SIZE (2026-11-03)
    if C is not None and a < C["reach"] < b and all(t in C["laid"] for t in names):   # a stretch reaching past the cube's reach: what it holds a view of it, the rest built - read as one
        return Joined(matrix(ds, kind, floor, size, a, C["reach"], parts, ids, flow), matrix(ds, kind, floor, size, C["reach"], b, parts, ids, flow))
    if size == mx["size"] and not flow and b <= int(mx["ends"][-1]) and (s_end is None or b >= s_end[1]):   # the kept size over kept days, the end a candle boundary: a view of the kept cube, nothing copied (an end inside a candle: that candle built as it stands there, below) (a stretch reaching past them - the session under way - is built through the accessor, whose store holds the feed's tail)
        rows = np.array([mx["row"][m["t"]] for m in recs], dtype=np.int64)
        w1 = max(v0, v1)                                                        # the view's days: the kept days the stretch holds - none for an empty stretch (the slice had been forced to a day: the facts table stepped the final candle twice at the first instant after it, 2026-11-03)
        M = Matrix(kind, floor, size, tuple(parts), a, b, names, mx["starts"][v0:w1], mx["ends"][v0:w1], FIELDS, mx["cube"], rows, v0, member1[:, v0 - k0:w1 - k0], np.arange(v0, w1), True)
    else:
        sl = XT.slots(cal, a, b, size, parts)                         # the slots begun in [a, b) (the one rule, 2026-10-14): the candle holding b among them, built as it stands there
        starts = np.array([s_ for s_, _e in sl], dtype=np.int64)
        ends = np.array([e_ for _s, e_ in sl], dtype=np.int64)
        kept = np.clip(np.searchsorted(mx["starts"], starts, side="right") - 1, k0, max(k0, k1 - 1)) if len(starts) else np.zeros(0, dtype=np.int64)   # each slot's trading day in the kept matrix; a trading day the facts do not hold yet carries the last held one's membership
        member = member1[:, kept - k0] if (k1 > k0 and len(starts)) else np.zeros((len(recs), len(starts)), dtype=bool)
        at = cube_serves(C, names, starts, b)
        if at is not None:                                             # THE UNIVERSES' CUBE HOLDS EVERY NAME ASKED WHOLE, EVERY SLOT ASKED ONE OF ITS OWN: a view of it, nothing read
            M = Matrix(kind, floor, size, tuple(parts), a, b, names, starts, ends, FIELDS, C["cube"], at[0], 0, member, kept, True, cols=at[1])
        else:
            if C is None and not flow and b <= final and len(starts):
                want(size)                                             # no cube at this size yet, and a settled stretch with slots asked: the data refresh lays one
            fields = FIELDS + (("mfv", "lit") if flow else ())
            cells = np.full((len(recs), len(starts), len(fields)), np.nan)
            if b > int(mx["ends"][-1]) and len(starts):                    # the stretch reaches the session under way: every name's tail asked at once (candles.live_ahead), then read
                candles.live_ahead(names, size)
            import derivations as _dv
            for i, m in enumerate(recs):
                if not len(starts):
                    break                                                  # a stretch no slot begins in: an empty matrix, nothing read
                _dv.tick(i, len(recs))                                     # the asking job's cancellation stops the build here
                cols = candles.rows(m["t"], size, a, b, parts, False, flow)
                on = (cols["start"] >= starts[0]) & (cols["start"] <= starts[-1])   # the accessor answers every candle overlapping [a, b); the matrix holds those begun in it
                if not on.all():
                    cols = {k: v[on] for k, v in cols.items()}
                lay(starts, cols["start"], cols, cells[i], fields)
            M = Matrix(kind, floor, size, tuple(parts), a, b, names, starts, ends, fields, cells, None, 0, member, kept, False)
    if b > final and stamp is None:
        return M                                                               # candles the store can still write, read from no reply: built for the ask
    return _KEPT.put(key, M)


def floor_mask(cal, starts, ends, close, shares, floor, look=LOOK, min_obs=MIN_OBS):
    """THE LIQUIDITY FLOOR OVER SLOTS (a trading day its unit): for each slot, the median of a trading day's dollars (its close x
    its shares) over the last `look` trading days ended by the slot's end (none until `min_obs` are in) >= floor. `starts` / `ends` the
    slots (moments), `close` / `shares` the name's values per slot (NaN none). Bool per slot."""
    import pandas as pd
    unit_s, unit_e = XT.span_many(cal, starts, "1D")               # the calendar unit each slot lies in
    uniq, inv = np.unique(unit_s, return_inverse=True)
    dollars = np.full(len(uniq), np.nan)
    unit_end = np.zeros(len(uniq), dtype=np.int64)
    for g in range(len(uniq)):
        sel = np.flatnonzero(inv == g)
        unit_end[g] = unit_e[sel[0]]
        c = close[sel]
        v = shares[sel]
        ok = ~np.isnan(c)
        if ok.any() and not np.isnan(v[ok]).all():
            dollars[g] = float(c[ok][-1]) * float(np.nansum(v[ok]))
    med = pd.Series(dollars).rolling(look, min_periods=min_obs).median().to_numpy()
    verdict = med >= floor
    k = np.searchsorted(unit_end, ends, side="right") - 1          # the last unit ended by the slot's end
    return np.where(k >= 0, verdict[np.maximum(k, 0)], False)


# ---------------------------------------------------------------- staleness and the build -------------------------------------------
def _newest_mtime(folder, keep):
    try:
        return max((p.stat().st_mtime for p in Path(folder).iterdir() if keep(p.name)), default=0.0)
    except FileNotFoundError:
        return 0.0


def stale(root=None):
    """What must be rebuilt: ('facts', why) when the facts are missing, this module is newer, a confirmed correction, the store's
    sessions (candle_store.market_state's changed_at), the split feed or a fact cache (earnings, EPS, reference) moved past them;
    ('matrix', why) when the world matrix is missing or belongs to other facts; None when current."""
    import candle_store
    import ingest
    f = facts_path()
    if not f.exists():
        return ("facts", "no facts yet")
    fm = fileio.stat(f).st_mtime
    if HERE.stat().st_mtime > fm:
        return ("facts", "the builder changed")
    if paths.CORRECTIONS.exists() and paths.CORRECTIONS.stat().st_mtime > fm:
        return ("facts", "a confirmed correction")
    changed = candle_store.market_state("1D", ingest.places(root)[1]).get("changed_at") or 0.0
    if changed > fm:
        return ("facts", "the store's sessions moved")
    is_fact = lambda name: name.endswith(".json") and not name.startswith("_")
    if max(_newest_mtime(paths.INGEST, lambda n: n == "splits_feed.json"), _newest_mtime(paths.EARN, is_fact), _newest_mtime(paths.QUARTERS, is_fact), _newest_mtime(paths.REF, is_fact)) > fm:
        return ("facts", "a fact cache moved")
    j = matrix_json("1D", SET)
    if not j.exists():
        return ("matrix", "no world matrix yet")
    if fileio.read_json(j).get("facts_built") != load_facts()["built"]:
        return ("matrix", "the matrix belongs to older facts")
    return None


def build(log=print, progress=None, fetch=None, root=None):
    """The facts when stale, then the world matrix at 1D when stale. Returns what stands: names (the securities), through, coverage (the
    facts' - the ones built now or the ones on disk), and the matrix built when it was."""
    out = {}
    s = stale(root)
    if s is not None and s[0] == "facts":
        log(f"facts: {s[1]} - building")
        f = build_facts(root=root, log=log, fetch=fetch, progress=progress)
        out["built_facts"] = True
        s = stale(root)
    f = load_facts()
    out.update(names=len(f["securities"]), through=f["through"], coverage=f["coverage"])
    if s is not None and s[0] == "matrix":
        log(f"matrix: {s[1]} - building")
        out["matrix"] = build_matrix("1D", SET, log=log, progress=progress)
    j = matrix_json("1D", SET)
    keep = {facts_file(f["built"]).name} | ({facts_file(fileio.read_json(j)["facts_built"]).name} if j.exists() else set())
    gone = sweep_facts(keep)                                                    # the stamped facts no cube names and the newest does not carry
    if gone:
        log("swept " + ", ".join(gone))
    return out


# ---------------------------------------------------------------- rigs --------------------------------------------------------------
def _provenance_selftest(sample=400):
    """THE PROVENANCE RIG on the built facts - one source per field, asserted, not believed: name / type / shares / sic / cik == the ref/
    record's (or null without one) for every sampled holder; gics == the CSV's for names it lists, null elsewhere; a security that no
    longer holds its ticker carries none of the holder's eps / earnings / gics; no market cap and no sector in the file; the stretches,
    splits, memberships and releases are moments (whole nanoseconds), each stretch's start before its end; a life begins at a moment and
    is open to the right exactly when the security holds its ticker and its reference record does not say the listing is inactive
    (Sealed Air, taken private in April 2026, ended); coverage counts agree."""
    import random
    import dataset_meta as dm
    import sp500_universe as spu
    src = HERE.read_text(encoding="utf-8")
    col = "Secur" + "ity"
    assert (col + '"]') not in src and ("'" + col + "']") not in src, "world.py indexes the CSV name column"
    facts = load_facts()
    recs = facts["securities"]
    meta = spu.members_frame().copy(); meta["sym"] = meta["Symbol"].str.replace(".", "-", regex=False); meta = meta.set_index("sym")
    rng = random.Random(7)
    picks = rng.sample(recs, min(sample, len(recs))) + [r for r in recs if r["holder"] and r["stretches"][-1][0] in ("AAPL", "SPCX", "BRK-B", "GLD", "SEE")]
    fails = []
    for r in picks:
        t = r["t"]
        label = r["stretches"][-1][0]
        if "mcap" in r or "sector" in r:
            fails.append(f"{t}: the facts carry a derived field")
        for key in ("stretches", "sp"):
            for st in r[key]:
                a, b = (st[1], st[2]) if key == "stretches" else (st[0], st[1])
                if not (isinstance(a, int) and isinstance(b, int) and a < b):
                    fails.append(f"{t}: {key} not a stretch of moments: {st}")
        if any(not isinstance(x[0], int) for x in r["split_moments"]) or any(not isinstance(x, int) for x in r["earn"]):
            fails.append(f"{t}: a split or a release that is not a moment")
        life = r["life"]
        if not (isinstance(life[0], int) and (life[1] is None or (isinstance(life[1], int) and life[0] < life[1] <= facts["span"][1]))):
            fails.append(f"{t}: a life that is not a stretch of moments open to the right or ended inside the facts' span: {life}")
        if not r["holder"]:
            if life[1] is None:
                fails.append(f"{t}: a security whose ticker a later one carries has a life open to the right")
            if r.get("eps") is not None or r.get("earn") or r.get("gics") is not None:
                fails.append(f"{t}: a security that no longer holds its ticker carries the holder's eps / earnings / gics")
            continue
        ref = reference.record(label) or {}
        cs = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
        want = {"name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
                "shares": float(cs) if cs else None, "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None}
        for k, v in want.items():
            if r.get(k) != v:
                fails.append(f"{t}: {k} = {r.get(k)!r}, ref says {v!r}")
        if (life[1] is None) != (ref.get("active") is not False):
            fails.append(f"{t}: the life is {'open' if life[1] is None else 'ended'} but the reference record says active = {ref.get('active')!r}")
        g = str(meta.at[label, "GICS Sector"]) if label in meta.index else None
        if r.get("gics") != g:
            fails.append(f"{t}: gics = {r.get('gics')!r}, CSV says {g!r}")
    cov = facts.get("coverage") or {}
    for k in ("shares", "type", "gics", "sic", "eps"):
        n = sum(1 for r in recs if r.get(k) is not None)
        if cov.get(k) != n:
            fails.append(f"coverage[{k}] = {cov.get(k)}, records say {n}")
    for f in fails[:10]:
        print("FAIL", f)
    print(("PASS  " if not fails else "FAIL  ") + f"the facts' provenance: one source per field, every stretch a stretch of moments, a life open while the listing is active ({len(picks)} names checked)")
    return not fails


def _rig_selftest():
    """The matrix laid by hand and the floor over slots by hand."""
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS  " if cond else "FAIL  ") + name, note if not cond else "")
    cal = XT.Calendar.xnys()
    a, b = XT.stretches(cal, [("2024-03-04", "2024-03-08")])[0]
    slots = XT.slots(cal, a, b, "1D", EVERY_PART)
    ss = np.array([s for s, _e in slots], dtype=np.int64)
    cube = np.full((2, len(slots), len(FIELDS)), np.nan)
    cols = {"start": ss[[1, 2, 4]], "o": np.array([1.0, 2.0, 3.0]), "h": np.array([1.5, 2.5, 3.5]), "l": np.array([0.5, 1.5, 2.5]), "c": np.array([1.2, 2.2, 3.2]),
            "v": np.array([10.0, 20.0, 30.0]), "vw": np.array([1.1, 2.1, 3.1]), "n": np.array([1.0, 2.0, 3.0])}
    fl = lay(ss, cols["start"], cols, cube[0])
    chk("THE MATRIX LAID BY HAND: three candles on Tuesday, Wednesday and Friday land on their slots, the first and last slot index 1 and 4, Monday and Thursday stay NaN, the second row untouched",
        fl == (1, 4) and cube[0, 2, FIELDS.index("c")] == 2.2 and np.isnan(cube[0, 0]).all() and np.isnan(cube[0, 3]).all() and np.isnan(cube[1]).all() and cube[0, 4, FIELDS.index("v")] == 30.0, (fl, cube[0, :, 3].tolist()))
    chk("a security with no candles lays nothing (None)", lay(ss, np.empty(0, dtype=np.int64), cols, cube[1]) is None)
    import tempfile
    g = globals()
    world_was = g["WORLD"]
    td = Path(tempfile.mkdtemp(prefix="orchard-world-pair-"))
    try:                                                                       # THE WORLD IS ONE VERSION (2026-10-14): a reader loads the cube with the facts it was built from, whatever facts.json says now
        g["WORLD"] = td
        (td / "1D").mkdir()
        def put_facts(stamp):
            f = {"built": stamp, "through": "2024-03-04", "coverage": {}, "securities": [{"t": "A", "label": "A", "life": [0, None], "labels": [], "splits": [], "member": [], "earn": []}]}
            facts_path().write_text(json.dumps(f)); facts_file(stamp).write_text(json.dumps(f))
        def put_matrix(stamp, name):
            cube_p = td / "1D" / name
            np.zeros((1, 2, len(FIELDS))).tofile(cube_p)
            matrix_json("1D", SET).write_text(json.dumps({"size": "1D", "set": SET, "parts": [1, 1, 1], "shape": [1, 2, len(FIELDS)], "ids": ["A"], "starts": [0, 10], "ends": [10, 20],
                                                           "first": [0], "last": [1], "file": name, "facts_built": stamp, "built": stamp}))
        put_facts("2024-03-05T00:00:01"); put_matrix("2024-03-05T00:00:01", "w~1.bin")
        f1, m1 = load_world("1D", SET); v1 = version("1D", SET)
        put_facts("2024-03-05T00:00:02")                                       # the builder's newer facts land; the cube is minutes away
        f2, m2 = load_world("1D", SET); v2 = version("1D", SET)
        put_matrix("2024-03-05T00:00:02", "w~2.bin")
        f3, m3 = load_world("1D", SET)
        gone = sweep_facts({facts_file("2024-03-05T00:00:02").name})
        chk("THE WORLD IS ONE VERSION: a reader loads the cube with the facts it was built from - the newer facts.json landing before its cube changes nothing (the same pair, the same version), "
            "the new matrix json brings its own facts; the sweep keeps the stamped facts a cube names and removes the rest",
            f1["built"] == "2024-03-05T00:00:01" and m1["facts_built"] == "2024-03-05T00:00:01" and f2["built"] == "2024-03-05T00:00:01" and m2["facts_built"] == "2024-03-05T00:00:01" and v1 == v2
            and f3["built"] == "2024-03-05T00:00:02" and m3["built"] == "2024-03-05T00:00:02" and gone == [facts_file("2024-03-05T00:00:01").name] and facts_file("2024-03-05T00:00:02").exists(),
            (f1["built"], f2["built"], f3["built"], v1 == v2, gone))
        del m1, m2, m3
        import candles as _cn                                                  # THE BUILD READS BY THE FACTS IT BUILDS (2026-10-16): a security the loaded world never knew
        seen, rows_was = [], _cn.rows
        def _rows(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
            seen.append((sid, world is not None and sid in world["by_t"]))
            return {"start": np.empty(0, dtype=np.int64)}
        f_new = {"built": "2024-03-05T00:00:03", "through": "2024-03-04", "span": [int(ss[0]), int(slots[-1][1])], "coverage": {},
                 "securities": [{"t": t_, "holder": True, "stretches": [[t_.split("@")[0], int(ss[0]), int(slots[-1][1])]], "split_moments": [], "earn": [], "shares": 1e6} for t_ in ("A", "NEW@2024-03-07")]}
        facts_path().write_text(json.dumps(f_new)); facts_file(f_new["built"]).write_text(json.dumps(f_new))
        _cn.rows = _rows
        try:
            build_matrix("1D", SET, log=lambda *_: None)
        finally:
            _cn.rows = rows_was
        chk("THE BUILD READS BY THE FACTS IT BUILDS: a security the loaded world never knew (listed since it was built) is read with the new facts' records - every security asked, each known to the records it was read by",
            [s_ for s_, _k in seen] == ["A", "NEW@2024-03-07"] and all(k_ for _s, k_ in seen), seen)
        # A CUBE IS LAID FROM ITS OWN INPUTS (2026-10-19): newer facts that change only what no cell holds (a share count, a name) are paired
        # with the cube on disk - the same cube file, the json naming the new facts, nothing read; a split, a ticker's stretch, the store's
        # state or the builder's code moved lays a new cube; the key carries this file's code
        import candle_store as _cs
        state_was = _cs.market_state
        def facts_v(stamp, mutate):
            fv = json.loads(json.dumps(f_new)); fv["built"] = stamp; mutate(fv["securities"][0])
            facts_path().write_text(json.dumps(fv)); facts_file(stamp).write_text(json.dumps(fv))
        def lay_again():
            seen.clear(); _cn.rows = _rows
            try:
                r_ = build_matrix("1D", SET, log=lambda *_: None)
            finally:
                _cn.rows = rows_was
            return r_, fileio.read_json(matrix_json("1D", SET)), sorted(p_.name for p_ in (td / "1D").glob("*.bin"))
        j0 = fileio.read_json(matrix_json("1D", SET))
        facts_v("2024-03-05T00:00:04", lambda s_: s_.update(shares=2e6, name="renamed"))
        r1, j1, bins1 = lay_again()
        read1 = list(seen)
        facts_v("2024-03-05T00:00:05", lambda s_: s_.update(split_moments=[[int(ss[2]), 2.0]]))
        r2, j2, bins2 = lay_again()
        _cs.market_state = lambda size, root=None: dict(state_was(size, root), changed_at=123.0)
        try:
            facts_v("2024-03-05T00:00:06", lambda s_: s_.update(split_moments=[[int(ss[2]), 2.0]]))   # the cube on disk's own inputs: only the store moved
            r3, j3, bins3 = lay_again()
        finally:
            _cs.market_state = state_was
        import hashlib as _hl
        chk("A CUBE IS LAID FROM ITS OWN INPUTS: newer facts changing only a share count and a name are paired with the cube on disk (nothing read, the same cube file, the json naming the new facts); a split moved lays a new cube; the store's state moved lays a new cube; the key carries this builder's code",
            r1.get("paired") == j0["file"] and not read1 and j1["file"] == j0["file"] and j1["facts_built"] == "2024-03-05T00:00:04" and j1["laid_from"] == j0["laid_from"]
            and not r2.get("paired") and j2["laid_from"]["inputs"] != j0["laid_from"]["inputs"] and j2["facts_built"] == "2024-03-05T00:00:05"
            and not r3.get("paired") and j3["laid_from"]["store"] == 123.0 and j3["laid_from"]["inputs"] == j2["laid_from"]["inputs"]
            and j0["laid_from"]["code"] == _hl.sha256(HERE.read_bytes()).hexdigest(),
            (r1, j1.get("facts_built"), r2, r3, bins1, bins2, bins3))
    finally:
        g["WORLD"] = world_was
    try:
        lay(ss, np.array([ss[1] + 1]), cols, cube[1]); bad = False
    except ValueError:
        bad = True
    chk("a candle beginning at no slot is refused, naming it", bad)
    # THE SLOTS A MEASURE READS: begun at or after a, ended by b; a stretch ending inside a candle leaves it out, unless that candle is under way at the clock
    H = 3_600 * 10 ** 9; now = XT.now_ns()
    st4 = np.array([now - 40 * H, now - 30 * H, now - 20 * H, now - 10 * H], dtype=np.int64)
    settled = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(st4[-1] + 10 * H), ["A"], st4, st4 + 10 * H, FIELDS, np.zeros((1, 4, len(FIELDS))), None, 0, np.ones((1, 4), dtype=bool), np.arange(4), False)
    under = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(now + 5 * H), ["A"], st4, np.append(st4[:3] + 10 * H, now + 5 * H), FIELDS, np.zeros((1, 4, len(FIELDS))), None, 0, np.ones((1, 4), dtype=bool), np.arange(4), False)
    chk("A STRETCH ENDING INSIDE A CANDLE HOLDS IT AS IT STANDS THERE (2026-10-14: the matrix builds it cut at the end); the slot before a moment is the one holding it, or the last ended by it at a boundary",
        settled.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and settled.slots(int(st4[1]), int(st4[3] + 10 * H)) == (1, 4) and settled.before(int(now - 5 * H)) == 3 and settled.before(int(st4[1])) == 0 and settled.before(int(st4[0])) == -1,
        (settled.slots(int(st4[1]), int(now - 5 * H)), settled.before(int(now - 5 * H))))
    chk("the candle under way at the clock is read as what it holds so far: a stretch ending inside it holds it, and it is the slot before a moment inside it",
        under.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and under.before(int(now - 5 * H)) == 3 and under.slots(int(st4[1]), int(st4[3])) == (1, 3),
        (under.slots(int(st4[1]), int(now - 5 * H)), under.before(int(now - 5 * H))))
    # A STRETCH REACHING PAST THE KEPT END, READ AS ONE: the settled piece (A, B over three slots) and the tail (B alone, one slot under way) joined
    cl = np.full((2, 3, len(FIELDS)), np.nan); cl[0, :, FIELDS.index("c")] = [1.0, 2.0, 3.0]; cl[1, :, FIELDS.index("c")] = [10.0, 20.0, 30.0]
    left = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(st4[3]), ["A", "B"], st4[:3], st4[:3] + 10 * H, FIELDS, cl, None, 0, np.array([[True, True, False], [True, True, True]]), np.arange(3), False)
    cr = np.full((1, 1, len(FIELDS)), np.nan); cr[0, 0, FIELDS.index("c")] = 40.0
    right = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[3]), int(now + 5 * H), ["B"], st4[3:], np.array([now + 5 * H]), FIELDS, cr, None, 0, np.ones((1, 1), dtype=bool), np.array([2]), False)
    J = Joined(left, right)
    v = J.vals("c", 0, 4)
    chk("JOINED: the names are the settled piece's; its closes over the whole stretch read the settled piece then the tail (A, out of the set on the third slot and with no tail: NaN there); the membership and the slots follow",
        J.ids == ["A", "B"] and J.m == 4 and v[1].tolist() == [10.0, 20.0, 30.0, 40.0] and v[0, :2].tolist() == [1.0, 2.0] and np.isnan(v[0, 2]) and np.isnan(v[0, 3])
        and J.member.tolist() == [[True, True, False, False], [True, True, True, True]] and J.kept.tolist() == [0, 1, 2, 2] and int(J.ends[-1]) == now + 5 * H, (J.ids, v.tolist(), J.member.tolist()))
    chk("...a read across the seam and one inside the tail: masked, A's third slot (out of the set) reads NaN; the tail's slot is the one under way at the clock",
        J.vals("c", 2, 4)[1].tolist() == [30.0, 40.0] and np.isnan(J.vals("c", 2, 3)[0, 0]) and J.vals("c", 2, 3, masked=False)[0, 0] == 3.0 and J.vals("c", 3, 4)[1, 0] == 40.0
        and J.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and J.before(int(now - 5 * H)) == 3, J.vals("c", 2, 4).tolist())
    none = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[3]), int(st4[3]) + 1, ["B"], np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), FIELDS, np.full((1, 0, len(FIELDS)), np.nan), None, 0, np.zeros((1, 0), dtype=bool), np.zeros(0, dtype=np.int64), False)
    J0 = Joined(left, none)
    chk("...a tail holding no slot (the clock before the first candle of the day has begun): the joined matrix is the settled piece",
        J0.m == 3 and np.array_equal(J0.vals("c", 0, 3), left.vals("c", 0, 3), equal_nan=True) and J0.member.shape == (2, 3) and J0.before(int(st4[3]) + 1) == 2, (J0.m, J0.vals("c", 0, 3).tolist()))
    # THE SLOT UNDER WAY IS KEPT BY THE REPLY IT WAS READ FROM (2026-10-31, 2026-11-01): a stretch reaching past the moment the store's
    # candles are final through is read as the final candles kept under their own key and the rest as far as the market's data reaches,
    # kept by the reply - asked again with the same reply: never read again; with the next: what the store holds then
    import candles as _cn
    days3 = [d for d in cal.dates if d >= "2024-03-04"][:3]
    st3 = XT.stretches(cal, [(d, d) for d in days3])
    ss3 = np.array([s for s, _e in st3], dtype=np.int64)
    se3 = np.array([e for _s, e in st3], dtype=np.int64)
    rec_a = {"t": "A", "row": 0, "first": 0, "last": 2}
    ds_h = {"matrix": {"size": "1D", "starts": ss3, "ends": se3, "cube": np.zeros((1, 3, len(FIELDS))), "row": {"A": 0}}, "recs": [rec_a], "by_t": {"A": rec_a}, "mtime": "rig-under-way"}
    hour = XT.size_named(1, "hour")
    ver, asked = [1.0], []

    def rows_h(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
        sl = XT.slots(cal, t0, t1, size, parts)
        asked.append((int(t0), int(t1)))
        n_ = len(sl)
        out = {f: np.full(n_, ver[0]) for f in FIELDS}
        out["start"], out["end"] = np.array([s for s, _e in sl], dtype=np.int64), np.array([e for _s, e in sl], dtype=np.int64)
        return out
    rows_was, settled_was, ahead_was, known_was = _cn.rows, _cn.settled_through, _cn.live_ahead, _cn.known_by
    s3 = int(XT.parts_ns(cal, days3[2])[0])                                    # the third day's start: from here the store can still write
    a3, b3 = int(ss3[0]), int(se3[2])
    reply = [b3, "the first reply"]                                            # how far the market's data reaches, and the reply it was read from
    _cn.rows, _cn.settled_through, _cn.live_ahead = rows_h, (lambda: s3 // 1_000_000), (lambda *a, **k: None)
    _cn.known_by = lambda t: (min(int(t), reply[0]), reply[1])
    try:
        j1 = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
        ver[0], n1 = 2.0, len(asked)
        j1b = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])   # the same reply: never read again
        n1b = len(asked)
        reply[1] = "the next reply"
        j2 = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
        fin = matrix(ds_h, "full", 0.0, hour, a3, s3, EVERY_PART, ids=["A"])
        reply[0], reply[1] = s3 + 3 * 3_600 * XT.NS + 1, "a reply reaching three hours into the day"
        jr = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
    finally:
        _cn.rows, _cn.settled_through, _cn.live_ahead, _cn.known_by = rows_was, settled_was, ahead_was, known_was
    c1, c1b, c2 = j1.vals("c", 0, j1.m), j1b.vals("c", 0, j1b.m), j2.vals("c", 0, j2.m)
    k3 = int(np.searchsorted(j2.starts, s3))
    chk("THE SLOT UNDER WAY IS KEPT BY THE REPLY IT WAS READ FROM: a stretch reaching past the moment the store's candles are final through is the final candles kept under their own key "
        "(asked again: the same matrix, never read again) and the rest as far as the data reaches (asked again with the same reply: never read again; with the next: what the store holds then)",
        isinstance(j1, Joined) and np.all(c1 == 1.0) and np.all(c1b == 1.0) and n1b == n1 and 0 < k3 < j2.m and np.all(c2[0, :k3] == 1.0) and np.all(c2[0, k3:] == 2.0)
        and asked[n1:n1 + 1] == [(s3, b3)] and fin is j1.left is j2.left, (c2.tolist(), asked))
    chk("...THE WORLD AS ITS DATA REACHES: a reply reaching three hours into the day lays the stretch to there - the candles begun after it, nothing of which has come, not laid",
        int(jr.starts[-1]) <= reply[0] < int(jr.ends[-1]) and jr.m == k3 + 4 and int(jr.ends[-1]) - int(jr.starts[-1]) > 0, (jr.m, k3, [XT.wall(int(x))[11:16] for x in jr.starts[k3:]]))
    # THE FLOOR OVER SLOTS: five 1-day slots, then the same five trading days as 15-minute slots - the same verdicts at the days' ends; inside a day the previous day's verdict holds
    week = XT.stretches(cal, [(d, d) for d in ("2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08")])
    ds = np.array([s for s, _e in week], dtype=np.int64); de = np.array([e for _s, e in week], dtype=np.int64)
    close = np.array([10.0, 10.0, 10.0, 10.0, 10.0]); shares = np.array([1e6, 3e6, 5e6, 7e6, 9e6])   # dollars 10M, 30M, 50M, 70M, 90M
    m1 = floor_mask(cal, ds, de, close, shares, floor=45e6, look=3, min_obs=2)
    chk("the floor at 1-day slots by hand (look 3, min 2, floor $45M; dollars 10, 30, 50, 70, 90 M): medians - , 20, 30, 50, 70 -> F F F T T",
        m1.tolist() == [False, False, False, True, True], m1.tolist())
    fine = XT.slots(cal, week[0][0], week[-1][1], "15m", EVERY_PART)        # every quarter-hour of the five trading days, 00:00 to 00:00
    fs = np.array([s for s, _e in fine], dtype=np.int64); fe = np.array([e for _s, e in fine], dtype=np.int64)
    unit_of = np.searchsorted(ds, fs, side="right") - 1
    c15 = np.full(len(fine), np.nan); v15 = np.full(len(fine), np.nan)
    for g in range(5):
        sel = np.flatnonzero(unit_of == g)
        c15[sel] = close[g]; v15[sel] = shares[g] / len(sel)                       # the unit's shares spread over its candles: the unit's sum is the same number
    m15 = floor_mask(cal, fs, fe, c15, v15, floor=45e6, look=3, min_obs=2)
    last_of = [int(np.flatnonzero(unit_of == g)[-1]) for g in range(5)]            # the slot ending at the trading day's end (00:00)
    first_of = [int(np.flatnonzero(unit_of == g)[0]) for g in range(5)]
    at_close = [int(np.flatnonzero((unit_of == g) & (fe == XT.parts_at(cal, ds[g])[2]))[0]) for g in range(5)]   # the session's last candle (ending 16:00)
    chk("the same trading days as 15-minute slots (every part): the slot ending at a day's end carries the day's verdict (F F F T T), the day's first slot and the "
        "session's last candle (16:00 - the trading day has not ended) the previous day's (F F F F T) - one rule, the same number at every size",
        [bool(m15[k]) for k in last_of] == [False, False, False, True, True] and [bool(m15[k]) for k in first_of] == [False, False, False, False, True]
        and [bool(m15[k]) for k in at_close] == [False, False, False, False, True], ([bool(m15[k]) for k in last_of], [bool(m15[k]) for k in first_of], [bool(m15[k]) for k in at_close]))
    # THE UNIVERSES' CUBE AT A SIZE (2026-11-03): laid from a hand world through the calendar's end, a view of it for the names it holds
    # whole (every part, the session alone), continued in place as the store settles, a row laid again over a correction or changed
    # inputs, a name that joins in a free row, a new file when the builder changed; a name the archive still lacks after asking read
    # through the accessor
    import candle_store as _cs2
    import dataset_query as _dq2
    G = globals()                                                              # the floor rig's loop above rebound g
    cube_of = G["cube"]                                                        # the hand matrix above is named cube too
    days4 = [d for d in cal.dates if d >= "2024-03-04"][:4]
    st4d = XT.stretches(cal, [(d, d) for d in days4])
    ss4 = np.array([s for s, _e in st4d], dtype=np.int64)
    se4 = np.array([e for _s, e in st4d], dtype=np.int64)
    recs4 = {t_: {"t": t_, "row": i_, "first": 0, "last": 3} for i_, t_ in enumerate(("A", "B", "L", "N"))}
    ds_c = {"matrix": {"size": "1D", "starts": ss4, "ends": se4, "cube": np.zeros((4, 4, len(FIELDS))), "row": {t_: i_ for i_, t_ in enumerate(("A", "B", "L", "N"))}},
            "recs": list(recs4.values()), "by_t": recs4, "mtime": "rig-cube", "built": "rig-cube"}
    facts_c = {"built": "rig-cube", "securities": [{"t": t_, "holder": True, "stretches": [[t_, int(ss4[0]), int(se4[-1])]], "split_moments": []} for t_ in ("A", "B", "L")]}
    names_c = ["A", "B", "L"]
    lacking = {"L"}
    ver_c, asked_c = [1.0], []
    def rows_c(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
        q_ = _cn._lack()
        if q_ is not None and sid in lacking:
            q_.lacked = True
        asked_c.append((sid, int(t0), int(t1), tuple(parts)))
        sl = XT.slots(cal, t0, t1, size, parts)
        out = {f: np.full(len(sl), ver_c[0]) for f in FIELDS}
        out["start"], out["end"] = np.array([s for s, _e in sl], dtype=np.int64), np.array([e for _s, e in sl], dtype=np.int64)
        return out
    day_start = [int(XT.parts_ns(cal, d)[0]) for d in days4]
    day_end = [int(XT.parts_ns(cal, d)[3]) for d in days4]
    settled_c = [day_start[2]]                                                 # the store final through the third day's start: two days settled
    fixes_c = []
    saved = (_cn.rows, _cn.settled_through, _cn.live_ahead, _cn.known_by, _cs2.fix_seq, _cs2.fixes_since, _dq2._load, G["load_facts"], G["universe_names"], G["WORLD"])
    _cn.rows, _cn.settled_through, _cn.live_ahead = rows_c, (lambda: settled_c[0] // 1_000_000), (lambda *a, **k: None)
    _cn.known_by = lambda t: (int(t), None)
    _cs2.fix_seq, _cs2.fixes_since = (lambda root=None: len(fixes_c)), (lambda seq, root=None: fixes_c[seq:])
    _dq2._load, G["load_facts"], G["universe_names"] = (lambda: ds_c), (lambda built=None: facts_c), (lambda ds: list(names_c))
    tdc = Path(tempfile.mkdtemp(prefix="orchard-world-cube-"))
    G["WORLD"] = tdc
    _CUBES.clear(); _WANTED.clear(); _KEPT.clear()
    a0c = int(ss4[0])
    try:
        r1 = keep_cube(hour, log=lambda *_: None)
        C1 = cube_of(hour)
        j1 = fileio.read_json(cube_json(hour))
        reach1 = int(C1["ends"][np.searchsorted(C1["ends"], settled_c[0], side="right") - 1])
        chk("THE UNIVERSES' CUBE LAID: no cube yet -> a new file with a row per name and room for more, the slots of the one cut over every part from the facts' start through the calendar's end, "
            "A and B laid whole through the last slot the store had settled (the second day's end), L - whose candles the archive lacks - not laid",
            r1["why"] == "no cube yet" and r1["laid"] == 2 and r1["lacking"] == 1 and r1["reach"] == reach1 == day_end[1] and C1["names"] == ["A", "B", "L"] and set(C1["laid"]) == {"A", "B"}
            and j1["shape"][0] == 3 + 64 and int(C1["starts"][0]) == a0c and int(C1["ends"][-1]) == XT.horizon(cal) and (tdc / hour / j1["file"]).exists()
            and all(s_ == s2 for s_, s2 in zip(C1["starts"].tolist(), [s for s, _e in XT.slots(cal, a0c, XT.horizon(cal), hour, EVERY_PART)])),
            (r1, C1["names"], sorted(C1["laid"]), j1["shape"], XT.wall(reach1), XT.wall(day_end[1])))
        n_asked = len(asked_c)
        V = matrix(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B"])
        Bt = matrix(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B", "L"])        # L unlaid: built through the accessor
        n_built = len(asked_c)
        every = XT.slots(cal, a0c, reach1, hour, EVERY_PART)
        chk("A VIEW OF THE CUBE: the names it holds whole over a stretch inside its reach read nothing - a view (no cube of its own), its cells the accessor's cell for cell against the "
            "built matrix that an unlaid name (L) still forces; the built one asked the accessor",
            V.view and not isinstance(V, Joined) and V.ids == ["A", "B"] and V.m == len(every) and n_asked == len(asked_c) - (n_built - n_asked) and n_built > n_asked
            and np.array_equal(V.vals("c", 0, V.m), Bt.vals("c", 0, Bt.m)[:2], equal_nan=True) and np.all(V.vals("c", 0, V.m) == 1.0) and V.nbytes < 10 ** 6 and not Bt.view,
            (V.view, V.m, len(every), n_asked, n_built, V.nbytes))
        S = matrix(ds_c, "full", 0.0, hour, a0c, reach1, _cn.SESSION, ids=["A", "B"])
        sess = XT.slots(cal, a0c, reach1, hour, _cn.SESSION)
        chk("...the session's slots alone: a view too - its slots the session's among the cube's every-part slots (a gap where the pre-market and after-hours slots lie), its cells 1.0",
            S.view and S.m == len(sess) and S.starts.tolist() == [s for s, _e in sess] and np.all(S.vals("c", 0, S.m) == 1.0) and S._cols is not None
            and int(np.diff(S._cols).max()) > 1 and len(asked_c) == n_built, (S.view, S.m, len(sess), S._cols[:6].tolist() if S._cols is not None else None))
        fv = fit(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B"])
        fb = fit(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B", "L"])
        chk("fit says so: a view costing nothing for the names laid, a build's bytes with L", fv[2] == 0 and fv[3] and fb[2] > 0 and not fb[3], (fv, fb))
        n0 = len(asked_c)
        J = matrix(ds_c, "full", 0.0, hour, a0c, day_end[2], EVERY_PART, ids=["A", "B"])          # past the cube's reach: the stretch it holds a view, the rest built
        chk("PAST THE CUBE'S REACH, READ AS ONE: the stretch the cube holds is a view, the third day built for the ask - the accessor asked from the reach on only, the cells 1.0 throughout",
            isinstance(J, Joined) and J.m == len(XT.slots(cal, a0c, day_end[2], hour, EVERY_PART)) and np.all(J.vals("c", 0, J.m) == 1.0)
            and all(t0_ >= reach1 for _s, t0_, _t1, _p in asked_c[n0:]) and len(asked_c) > n0, (type(J).__name__, J.m, [(XT.wall(x[1]), XT.wall(x[2])) for x in asked_c[n0:]]))
        # the store settles the third day: the cube continued in place - the same file, the new slots laid for A and B from the old reach, L still lacking
        ver_c[0], settled_c[0] = 2.0, day_start[3]
        n0 = len(asked_c)
        r2 = keep_cube(hour, log=lambda *_: None)
        C2 = cube_of(hour)
        reach2 = int(C2["ends"][np.searchsorted(C2["ends"], settled_c[0], side="right") - 1])
        V2 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        kk = int(np.searchsorted(V2.starts, day_start[2]))
        chk("CONTINUED IN PLACE: the third day settled -> the same file, A and B continued from the old reach (the accessor asked from there), their first two days still 1.0 and the "
            "third 2.0 in one view through the new reach; L still lacking",
            r2["why"] is None and r2["continued"] == 2 and r2["again"] == 0 and r2["lacking"] == 1 and C2["file"] == C1["file"] and reach2 == day_end[2] and C2["reach"] == reach2
            and all(t0_ == reach1 and t1_ == reach2 for _s, t0_, t1_, _p in asked_c[n0:] if _s != "L") and V2.view
            and np.all(V2.vals("c", 0, kk) == 1.0) and np.all(V2.vals("c", kk, V2.m) == 2.0) and kk > 0 and V2.m > kk, (r2, C2["file"] == C1["file"], XT.wall(reach2), kk, V2.m))
        # a correction of A's candles logged since: A laid again whole, B untouched
        fixes_c.append({"seq": 1, "size": "1m", "scope": "A", "first": days4[0], "at": 0.0})
        ver_c[0] = 3.0
        n0 = len(asked_c)
        r3 = keep_cube(hour, log=lambda *_: None)
        V3 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        chk("A CORRECTION LOGGED SINCE: A's row laid again whole (3.0 throughout, asked from the facts' start), B's cells as they were (1.0 then 2.0)",
            r3["why"] is None and r3["again"] == 1 and r3["continued"] == 0 and [x[0] for x in asked_c[n0:] if x[0] != "L"] == ["A"] and asked_c[n0][1] == a0c
            and np.all(V3.vals("c", 0, V3.m)[0] == 3.0) and np.all(V3.vals("c", 0, kk)[1] == 1.0) and np.all(V3.vals("c", kk, V3.m)[1] == 2.0), (r3, asked_c[n0:]))
        # B's inputs change (a split): B laid again whole
        facts_c["securities"][1]["split_moments"] = [[int(ss4[1]), 2.0]]
        r4 = keep_cube(hour, log=lambda *_: None)
        V4 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        chk("B'S INPUTS MOVED (a split): B's row laid again whole (3.0 throughout), nothing else", r4["again"] == 1 and r4["continued"] == 0 and r4["laid"] == 0 and np.all(V4.vals("c", 0, V4.m)[1] == 3.0), r4)
        # a name joins the universes: a free row; L's candles arrive: laid
        names_c.append("N"); facts_c["securities"].append({"t": "N", "holder": True, "stretches": [["N", int(ss4[0]), int(se4[-1])]], "split_moments": []})
        lacking.clear()
        r5 = keep_cube(hour, log=lambda *_: None)
        C5 = cube_of(hour)
        VN = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B", "L", "N"])
        chk("A NAME JOINS AND THE ARCHIVE CATCHES UP: N takes a free row and L is laid at last - the same file, four names whole, a view over all four",
            r5["laid"] == 2 and r5["lacking"] == 0 and C5["file"] == C1["file"] and C5["names"] == ["A", "B", "L", "N"] and set(C5["laid"]) == {"A", "B", "L", "N"} and VN.view and VN.ids == ["A", "B", "L", "N"]
            and np.all(VN.vals("c", 0, VN.m)[2:] == 3.0), (r5, C5["names"], sorted(C5["laid"]), VN.view))
        # the builder changed: a new file, the old one named no more
        jd = fileio.read_json(cube_json(hour)); jd["laid_from"] = {"code": "an older builder"}; fileio.write_json(cube_json(hour), jd)
        seen_files, every_was = [], G["JSON_EVERY"]
        G["JSON_EVERY"] = 0.0
        rows_plain = _cn.rows
        _cn.rows = lambda *a_, **k_: (seen_files.append(fileio.read_json(cube_json(hour))["file"]), rows_plain(*a_, **k_))[1]   # what the json names as each row is laid again
        try:
            r6 = keep_cube(hour, log=lambda *_: None)
        finally:
            _cn.rows, G["JSON_EVERY"] = rows_plain, every_was
        C6 = cube_of(hour)
        chk("THE BUILDER CHANGED: laid anew into a new file (every name whole again), the json naming it - and THE OLD CUBE SERVED UNTIL THE NEW ONE HELD EVERY NAME IT HAD: the json named the old file "
            "while each of the four was laid again (written only once all four stood)",
            r6["why"] == "the builder changed" and r6["laid"] == 4 and C6["file"] != C1["file"] and (tdc / hour / C6["file"]).exists()
            and len(seen_files) == 4 and all(f_ == C5["file"] for f_ in seen_files), (r6, C6["file"], seen_files))
        two = XT.size_named(2, "hour")
        W = matrix(ds_c, "full", 0.0, two, a0c, reach2, EVERY_PART, ids=["A"])
        chk("A SIZE WITH NO CUBE: built through the accessor, and marked wanted for the data refresh (the marker beside where its cube will be)",
            not W.view and cube_json(two).with_suffix(".wanted").exists() and cube_of(two) is None, (W.view, sorted(p_.name for p_ in (tdc / two).iterdir())))
        three = XT.size_named(3, "hour")
        frozen_was = XT.frozen
        XT.frozen = lambda: True
        try:
            W3 = matrix(ds_c, "full", 0.0, three, a0c, reach2, EVERY_PART, ids=["A"])
        finally:
            XT.frozen = frozen_was
        settled_c[0] = day_start[3]
        W4 = matrix(ds_c, "full", 0.0, three, day_start[3], day_end[3], EVERY_PART, ids=["A"])        # the day under way: built for the ask, no want
        W5 = matrix(ds_c, "full", 0.0, three, day_end[2], day_start[3], EVERY_PART, ids=["A"])        # between one day's end and the next's start: no slot begins - nothing to want
        chk("A WANT IS A READER'S, FOR A SETTLED STRETCH WITH SLOTS: a proving server (the frozen world) marks nothing, the candles under way built for an ask mark nothing, "
            "and a stretch no slot begins in marks nothing",
            not W3.view and not W4.view and W5.m == 0 and not cube_json(three).with_suffix(".wanted").exists(), sorted(p_.name for p_ in (tdc / three).iterdir()) if (tdc / three).exists() else "no folder")
        W6 = matrix(ds_c, "full", 0.0, "1D", int(se4[1]), int(se4[1]), EVERY_PART, ids=["A"])       # [t, t) at a kept day's end: the kept size, the end a boundary - the view branch
        W7 = matrix(ds_c, "full", 0.0, "1D", int(se4[1]), int(ss4[2]), EVERY_PART, ids=["A"])       # from one kept day's end to the next's start: no slot begins in it
        chk("AN EMPTY STRETCH IS AN EMPTY MATRIX (2026-11-03): a stretch [t, t) at a kept day's end, and one from that end to the next day's start, are views of no slot "
            "(the view's slice had been forced to a day: at the first instant after the final candle the facts table held that candle twice)",
            W6.view and W6.m == 0 and W6.member.shape == (1, 0) and W7.view and W7.m == 0 and W7.member.shape == (1, 0), (W6.m, W6.view, W6.member.shape, W7.m, W7.view))
    finally:
        _cn.rows, _cn.settled_through, _cn.live_ahead, _cn.known_by, _cs2.fix_seq, _cs2.fixes_since, _dq2._load, G["load_facts"], G["universe_names"], G["WORLD"] = saved
        _CUBES.clear(); _WANTED.clear(); _KEPT.clear()
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        ok = _rig_selftest()
        if facts_path().exists():
            ok = _provenance_selftest() and ok
        else:
            print("SKIP  the facts' provenance: no facts built on this machine yet")
        print("RESULT:", "ALL PASS" if ok else "FAIL")
        sys.exit(0 if ok else 1)
    import ingest
    try:
        print(build())
    except ingest.StoreIncomplete as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        sys.exit(2)
