"""THE ONE PIPELINE: build the single dataset the server slices on query, FROM THE DAY STORE.

Universe = THE COMPLETE MARKET — every ticker that appears in the day store (∪ survivorship-free S&P
members ∪ the commodity-ETF set, for safety). No floor, no candidate screen: the dataset IS the whole
universe. For each name: splice-repaired prices (px/o/h/l/vol/vw) + a per-day in_sp flag + the per-name
facts, EACH FROM EXACTLY ONE SOURCE (the manifest is a VIEW of the store: no field has two roads, no
stored derivation):
    field    source                                   note
    name     Polygon reference (ref/)                 every name, S&P included — the CSV's Security column is not read
    type     Polygon reference (ref/)                 fetched, never asserted
    shares   Polygon reference (ref/)                 COMPANY-LEVEL: weighted_shares if Polygon computed it, else class_shares (dataset_meta.company_shares); today's count
    class_shares  Polygon reference (ref/)            this listing's own count (the tooltip)
    sic      Polygon reference (ref/)                 the SEC code; the display sector is DERIVED by the server
    cik      Polygon reference (ref/)                 the SEC filer id; groups a multi-class issuer's listings (the server derives issuer_primary)
    gics     data/sp500_members.csv                   only names the CSV lists (S&P now); null elsewhere — a real unknown
    kind     the commodity-ETF list (COMMODITIES)     "commodity" | "stock"
    eps      QUARTERS store (EDGAR XBRL)              TTM diluted, dataset_meta._eps_ttm — a derivation kept for /members speed
    earn     EARN store (EDGAR 8-K 2.02)              event positions on the date axis (dataset_meta._earn_pos)
    in_sp    data/sp500_*.csv via sp500_universe      point-in-time membership per day
  market cap is NOT a field: shares × close is computed per day by the server (derivations), never copied.
  A name without a ref record keeps null name/type/shares/sic and is counted (`missing_ref` in the manifest) —
  unknown ≠ zero, and never a default. The provenance rig (`--selftest`) asserts every row of this table.
**No universe mask is baked in** —
the SERVER applies every universe filter (S&P via in_sp; $50M via computed dollar-volume; full) at
QUERY time, so a floor change costs nothing on the data side.

Source: the day store ONLY (researchv2/daystore.py, owned by ingest.py) — one binary session file per
trading day whose int32 cells ARE the dataset's cells (same scales, same NULL, encoded once at ingest),
so this build copies rows, never re-rounds. The store is complete BY CONSTRUCTION: `ingest.sessions()`
hands over the calendar only when every session file exists and raises StoreIncomplete (naming the
holes) otherwise — the build refuses honestly instead of reaching for a file that might not be there.

Emits .local/derived/dataset.bin + dataset_manifest.json (compact scaled-int32, windowed per name, per-name
byte offsets), COMMITTED ATOMICALLY: both written to temp names, then the manifest, then the blob
replaced in place — the running server keys its load on the blob's mtime and verifies the manifest's
blob_len against the blob it read, so a reader can never pair a new blob with an old manifest (or vice
versa) and cache garbage. Run by viz/refresh.py (background thread) whenever the store or a fact cache
moved past the dataset.
"""

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build/sync under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
import pandas as pd

import daystore as ds
import dataset_meta as dm
import identity as idn
import ingest
import sp500_universe as spu
from paths import REF, fact_file

ROOT = Path(__file__).resolve().parent.parent
from paths import DATASET_BIN as BIN, DATASET_MAN as MANOUT   # .local/derived: rebuilt from the store, never a source

FIELDS = ["px", "o", "h", "l", "vol", "vw"]                                    # the dataset's fields (the store also carries n)
NULL = ds.NULL
SCALES = {f: ds.SCALES[f] for f in FIELDS}
COMMODITIES = ["GLD", "IAU", "SLV", "CPER", "PPLT", "PALL", "DBB", "USO", "BNO", "UNG",
               "UGA", "DBA", "CORN", "WEAT", "SOYB", "CANE", "DBC", "PDBC"]


def load_store(dates, root=None, log=print):
    """Read every session file into ONE int32 cube [name, day, field] (NULL where a name has no bar) plus the
    sorted dash-form name list. Two passes: headers for the ticker union, then rows scattered by index."""
    root = Path(root or ds.DAYS)
    t0 = time.time()
    seen = set()
    for d in dates:
        _, tk, _ = ds.read_day(d, root)
        seen.update(tk)
    poly = sorted(seen)                                                        # Polygon's form (BRK.B); the dataset speaks dash-form (BRK-B)
    names = [t.replace(".", "-") for t in poly]
    order = np.argsort(np.array(names))                                        # dash-form sort order (the dataset's record order)
    poly = [poly[i] for i in order]
    names = [names[i] for i in order]
    pidx = {t: i for i, t in enumerate(poly)}
    fi = [ds.FIELDS.index(f) for f in FIELDS]
    cube = np.full((len(names), len(dates), len(FIELDS)), NULL, dtype=np.int32)
    for j, d in enumerate(dates):
        _, tk, mat = ds.read_day(d, root)
        rows = np.fromiter((pidx[t] for t in tk), dtype=np.int64, count=len(tk))
        cube[rows, j, :] = mat[:, fi]
        if j % 500 == 0:
            log(f"  store {j}/{len(dates)} ({time.time() - t0:.0f}s)")
    log(f"  store read: {len(names)} names x {len(dates)} sessions in {time.time() - t0:.0f}s ({cube.nbytes / 1e9:.2f} GB)")
    return names, cube


class IdentityIncomplete(Exception):
    """The ledger does not yet say who some tickers were: the build refuses rather than key a record by a label."""
    def __init__(self, msg, missing):
        super().__init__(msg)
        self.missing = missing


PRICE_FIELDS = ("px", "o", "h", "l", "vw")


def record_rows(rec, cube, have, di, D, dates_of=None):
    """One record's [D, F] int32 rows from the store's cube: each piece copied from the ticker that carried the security then;
    a confirmed correction re-bases every price before it (x factor) and every volume (/ factor) - a note on
    splits: the price changes, the holder's wealth does not."""
    rows = np.full((D, len(FIELDS)), NULL, dtype=np.int32)
    dates_of = dates_of if dates_of is not None else np.array(sorted(di, key=di.get))
    for pc in rec["pieces"]:
        a, b = di[pc["from"]], di[pc["to"]]
        seg = cube[have[pc["ticker"]], a:b + 1, :].copy()
        days_ = dates_of[a:b + 1]
        for first, factor in list(pc.get("rebase") or []) + list(pc.get("factors") or []):   # EVERY SPLIT OF THIS SECURITY (identity.assign_splits, the store is raw): every bar dated before `first`, prices x factor, volume / factor
            k = int(np.searchsorted(days_, first))
            if k > 0 and factor != 1.0:
                for f_i, fld in enumerate(FIELDS):
                    col = seg[:k, f_i]; ok = col != NULL
                    scaled = col[ok].astype(np.float64) * (factor if fld in PRICE_FIELDS else 1.0 / factor)
                    over = np.abs(scaled) > 2147483000                        # beyond what the store's int32 cell can hold (a serial reverse-splitter's early years at millions of dollars a share): unknown, never a wrapped number
                    col[ok] = np.where(over, NULL, np.rint(np.where(over, 0, scaled))).astype(np.int32); seg[:k, f_i] = col
        rows[a:b + 1, :] = seg
    return rows


def build(out_bin=BIN, out_manifest=MANOUT, root=None, log=print, fetch=None, ident_root=None, fixes=None, progress=None, split_feed=None):
    """Build the dataset from the day store at `root` (default paths.DAYS) into out_bin/out_manifest (atomic).
    Raises ingest.StoreIncomplete when the store lacks sessions its calendar names, IdentityIncomplete when the ledger could
    not be completed (a source failure: the next pass asks again). `fetch` / `ident_root` / `fixes` inject the rigs' fakes."""
    dates = ingest.sessions(root)                                              # complete by construction, or StoreIncomplete
    D = len(dates)
    cal = pd.to_datetime(dates)
    sp = set(spu.universe())                                                   # dash-form, survivorship-free S&P (kept for in_sp + any delisted member)
    comm = set(COMMODITIES)
    meta = spu.members_frame().copy()
    meta["sym"] = meta["Symbol"].str.replace(".", "-", regex=False)
    meta = meta.set_index("sym")
    sp_now = set(meta.index)
    member_by_day = [spu.members_asof(d) for d in cal]                          # frozensets (dash-form) per day

    store_names, cube = load_store(dates, root, log)
    have = {t: i for i, t in enumerate(store_names)}
    names = sorted(set(store_names) | sp | comm)
    log(f"{len(names)} names (complete market: {len(store_names)} in the store ∪ {len(sp)} S&P ∪ {len(comm)} commodity) x {D} sessions")

    PX = FIELDS.index("px")
    # into records; a ticker the source could not be asked about stops the build - a record keyed by a label is the bug itself.
    di = {d: j for j, d in enumerate(dates)}
    priced = {}
    for t, i in have.items():
        nz = np.flatnonzero(cube[i][:, PX] != NULL)
        if len(nz):
            priced[t] = ([dates[j] for j in nz], [float(cube[i][j, PX]) / SCALES["px"] for j in nz])
    t0 = time.time()
    ledger, id_errors = idn.sync(priced, fetch or ingest.Polygon(), dates, root=ident_root, progress=progress)
    missing_id = sorted(set(priced) - set(ledger))
    if missing_id:
        raise IdentityIncomplete(f"{len(missing_id)} ticker(s) without an identity (first: {missing_id[:5]}; source errors: {id_errors[:2]})", missing_id)
    px_at = lambda t, d: float(cube[have[t]][di[d], PX]) / SCALES["px"]
    fixes = idn.corrections() if fixes is None else fixes
    feed = ingest.split_feed(root) if split_feed is None else split_feed     # THE STORE IS RAW: every split is applied here, from the feed the ingest keeps, by identity
    records = idn.records(ledger, ratio_of=lambda t, a, b: idn.label_ratio(feed, fixes, t, a, b, px_at(t, a), px_at(t, b)), fixes=fixes)
    def px_ratio(ri, day):                                                # the guard's evidence: the RECORD's raw close on the split day (or the first priced session within five after it) over its last one before - across its labels (a rename on the split day: BTX's last bar, ERNA's first)
        if day not in di:
            return None
        j = di[day]; before = after = None
        for pc in records[ri]["pieces"]:
            row = cube[have[pc["ticker"]]][:, PX]; lo, hi = di[pc["from"]], di[pc["to"]]
            for k in range(max(lo, j - 5), min(hi, j - 1) + 1):
                if row[k] != NULL and row[k] > 0 and (before is None or k > before[0]):
                    before = (k, float(row[k]))
            for k in range(max(lo, j), min(hi, j + 4) + 1):
                if row[k] != NULL and row[k] > 0 and (after is None or k < after[0]):
                    after = (k, float(row[k]))
        return (after[1] / before[1]) if (before and after) else None
    idn.assign_splits(records, feed, fixes, px_ratio=px_ratio)
    rej = idn.assign_splits.rejected
    if rej:
        log(f"  {len(rej)} split record(s) the raw prices contradict, NOT applied (first: " + ", ".join(f"{t} {d} x{1 / f:.3g} vs a move of x{r:.3g}" for t, d, f, r in rej[:5]) + ")")
    log(f"identity: {len(priced)} tickers -> {len(records)} securities ({sum(1 for r in records if '~' in r['t'])} ended under a label that lives on, "
        f"{sum(1 for r in records if len(r['pieces']) > 1)} joined across a rename, {sum(1 for r in records if any(pc.get('rebase') for pc in r['pieces']))} re-based by a split) in {time.time() - t0:.0f}s")

    dates_arr = np.array(dates)
    blob = bytearray()
    out = []
    missing_ref = 0                                                            # names without a Polygon reference record (their name/type/shares/sic are null)
    t0 = time.time()
    for n, R in enumerate(sorted(records, key=lambda r: r["t"])):
        t = R["t"]; label = R["pieces"][-1]["ticker"]; living = t == label     # the record that carries its label LAST keeps the plain ticker; an ended security is T~YEAR
        rows = record_rows(R, cube, have, di, D, dates_arr)
        px = rows[:, PX]
        nz = np.flatnonzero(px != NULL)
        if len(nz) == 0:
            continue
        first, last = int(nz[0]), int(nz[-1])
        insp = np.zeros(last - first + 1, dtype=np.uint8)
        for pc in R["pieces"]:                                                 # membership is a fact about the LABEL on the day: L3 was in the index as LLL, whoever carries LLL now
            if pc["ticker"] in sp:
                for j in range(di[pc["from"]], di[pc["to"]] + 1):
                    if pc["ticker"] in member_by_day[j]:
                        insp[j - first] = 1
        # ONE SOURCE PER FIELD (the provenance table in the module docstring; the rig asserts it):
        #   name / type / shares / sic  <- Polygon reference (ref/), for EVERY name, S&P included — never the CSV's
        #                                  Security column, never an asserted type
        #   gics                        <- the S&P CSV, only for names it lists (a real unknown elsewhere)
        #   sector                      <- NOT a fact: the server derives the display sector from (gics, sic) in ONE
        #                                  function (dataset_meta.display_sector), provenance visible; commodity ETFs
        #                                  are their own kind, not a sector
        #   market cap                  <- NOT stored: shares × close is computed per day, everywhere
        # A missing ref record is a real unknown: every field null, and it is COUNTED (missing_ref), never defaulted.
        #   AN ENDED SECURITY (T~YEAR)  <- the identity ledger's own as-of answer: the reference store knows only who carries the
        #                                  label TODAY (L3 Technologies must not wear JX Luxventure's name, sector and share
        #                                  count); its eps / earnings are keyed by the label and are the living company's: null
        if living:
            rf = fact_file(REF, t)
            ref = json.loads(rf.read_text()) if rf.exists() else None
            if ref is None:
                missing_ref += 1
                ref = {}
        else:
            idf = R.get("id") or {}
            ref = {"name": idf.get("name"), "type": idf.get("type"), "sic": idf.get("sic"), "cik": idf.get("cik"), "weighted_shares": idf.get("wshares"), "class_shares": idf.get("shares")}
        shares = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
        rec = {"t": t, "name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
               "gics": str(meta.at[t, "GICS Sector"]) if (living and t in sp_now) else None,
               "kind": "commodity" if (living and t in comm) else "stock",
               "shares": float(shares) if shares else None,                  # COMPANY-LEVEL, derived by dataset_meta.company_shares from the two stored counts
               "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None,
               "label": label, "labels": [[pc["ticker"], pc["from"], pc["to"]] for pc in R["pieces"]], "sec": (R.get("id") or {}).get("figi"),
               "splits": sorted([first, float(factor)] for pc in R["pieces"] for first, factor in list(pc.get("rebase") or []) + list(pc.get("factors") or []) if factor != 1.0),   # THE SECURITY'S SPLITS (2026-10-02): every bar dated before `first` x factor (volume / factor) - the rule record_rows applies, read by candles.minutes for the raw minute store   # the label it carries last, the labels it carried and when, the security's id
               "eps": dm._eps_ttm(t) if living else None, "earn": dm._earn_pos(t, dates) if living else [], "first": first, "last": last, "off": {}}
        win = np.ascontiguousarray(rows[first:last + 1])
        for k, fld in enumerate(FIELDS):
            rec["off"][fld] = [len(blob), last - first + 1]
            blob += np.ascontiguousarray(win[:, k]).tobytes()
        rec["off"]["in_sp"] = [len(blob), last - first + 1]
        blob += insp.tobytes()
        pad = (-len(blob)) % 4
        if pad:
            blob += b"\x00" * pad
        out.append(rec)
        if n % 2000 == 0:
            log(f"  {n}/{len(records)} ({time.time() - t0:.0f}s)")

    # ATOMIC COMMIT (see docstring): temp files, then manifest, then blob. The blob's mtime is the
    # server's reload trigger; blob_len lets its loader prove the pair it read belongs together.
    out_bin, out_manifest = Path(out_bin), Path(out_manifest)
    btmp, mtmp = out_bin.with_suffix(".bin.tmp"), out_manifest.with_suffix(".json.tmp")
    btmp.write_bytes(blob)
    coverage = {"missing_ref": missing_ref, "splits_rejected": [[t, d, f, r] for t, d, f, r in rej],   # the feed's records the prices contradict: a visible fact, never silently dropped
                                                    # honest coverage counts: the status/chip read these, nothing defaults
                "shares": sum(1 for r in out if r["shares"] is not None), "type": sum(1 for r in out if r["type"] is not None),
                "gics": sum(1 for r in out if r["gics"] is not None), "sic": sum(1 for r in out if r["sic"] is not None),
                "eps": sum(1 for r in out if r["eps"] is not None)}
    mtmp.write_text(json.dumps({"dates": dates, "fields": FIELDS, "scales": SCALES, "null": NULL, "blob_len": len(blob),
                                "built": time.strftime("%Y-%m-%dT%H:%M:%S"), "coverage": coverage, "members": out}))
    os.replace(mtmp, out_manifest)
    os.replace(btmp, out_bin)
    log(f"wrote {out_bin.name} ({len(blob) / 1e6:.1f} MB) + {out_manifest.name} ({len(out)} names, through {dates[-1]}; "
        f"ref missing {missing_ref}, shares {coverage['shares']}, type {coverage['type']}, gics {coverage['gics']}, sic {coverage['sic']}, eps {coverage['eps']})")
    return {"names": len(out), "through": dates[-1], "blob_len": len(blob), "coverage": coverage}


def main():
    return build()


def _provenance_selftest(manifest=MANOUT, sample=400):
    """THE PROVENANCE RIG — one source per field, asserted on the built manifest, not believed:
      name / type / shares / sic  == the ref/ record's fields (or null when there is no record), for EVERY sampled name
      gics                        == the CSV's GICS Sector for names the CSV lists, null for every other name
      no market cap, no sector    in the manifest (both are derivations: computed per day / at load)
      the CSV's Security column   is not read anywhere in this module (the undeclared road provably absent)
      coverage counts             agree with the records
    Fails loudly with the first offending name; PASS otherwise."""
    import random
    src = Path(__file__).read_text(encoding="utf-8")
    col = "Secur" + "ity"                                                      # the CSV's name column, spelled so this line doesn't match itself
    assert (col + '"]') not in src and ("'" + col + "']") not in src, "build_dataset indexes the CSV name column"
    man = json.loads(Path(manifest).read_text())
    recs = man["members"]
    meta = spu.members_frame().copy(); meta["sym"] = meta["Symbol"].str.replace(".", "-", regex=False); meta = meta.set_index("sym")
    rng = random.Random(7)
    picks = rng.sample(recs, min(sample, len(recs))) + [r for r in recs if r["t"] in ("AAPL", "SPCX", "BRK-B", "GLD")]
    fails = []
    for r in picks:
        t = r["t"]
        if "mcap" in r or "sector" in r:
            fails.append(f"{t}: manifest carries a derived field ({'mcap' if 'mcap' in r else 'sector'})")
        if r["t"] != r["label"]:                                               # an ended security: its facts are the ledger's, and nothing keyed by the label may have leaked in
            if r.get("eps") is not None or r.get("earn") or r.get("gics") is not None:
                fails.append(f"{t}: an ended security carries the living label's eps / earnings / gics")
            continue
        rf = fact_file(REF, t)
        ref = json.loads(rf.read_text()) if rf.exists() else {}
        cs = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
        want = {"name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
                "shares": float(cs) if cs else None, "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None}
        for k, v in want.items():
            if r.get(k) != v:
                fails.append(f"{t}: {k} = {r.get(k)!r}, ref says {v!r}")
        g = str(meta.at[t, "GICS Sector"]) if t in meta.index else None
        if r.get("gics") != g:
            fails.append(f"{t}: gics = {r.get('gics')!r}, CSV says {g!r}")
    cov = man.get("coverage") or {}
    for k in ("shares", "type", "gics", "sic", "eps"):
        n = sum(1 for r in recs if r.get(k) is not None)
        if cov.get(k) != n:
            fails.append(f"coverage[{k}] = {cov.get(k)}, records say {n}")
    if fails:
        for f in fails[:10]:
            print("FAIL", f)
        raise SystemExit(f"provenance selftest: {len(fails)} failure(s)")
    print(f"provenance selftest: PASS ({len(picks)} names checked; coverage {cov})")


def _rows_selftest():
    """record_rows by hand: a record joined across two labels takes each stretch from the ticker that carried it; a confirmed
    1-for-13 reverse split re-bases every price before it (x13) and every volume (/13); a session with no bar stays NULL."""
    D = 6; dts = ["d%d" % j for j in range(D)]; di = {d: j for j, d in enumerate(dts)}
    have = {"OLD": 0, "NEW": 1, "TR": 2}
    cube = np.full((3, D, len(FIELDS)), NULL, dtype=np.int32)
    for j in range(3):
        cube[0, j, :] = [1000 + j, 1001, 1002, 999, 50, 1000]      # OLD carried the security on d0..d2
    for j in range(3, 6):
        cube[1, j, :] = [2000 + j, 2001, 2002, 1999, 70, 2000]     # NEW carries it from d3
    cube[1, 0, :] = [7, 7, 7, 7, 7, 7]                             # ... and NEW on d0 was ANOTHER security: it must not leak into the record
    for j in range(6):
        cube[2, j, :] = ([100, 100, 110, 90, 1300, 100] if j < 4 else [1300, 1300, 1310, 1290, 100, 1300])
    cube[2, 1, :] = NULL
    joined = {"pieces": [{"ticker": "OLD", "from": "d0", "to": "d2", "factors": []}, {"ticker": "NEW", "from": "d3", "to": "d5", "factors": []}]}
    r = record_rows(joined, cube, have, di, D)
    ok1 = [int(v) for v in r[:, 0]] == [1000, 1001, 1002, 2003, 2004, 2005]
    scaled = {"pieces": [{"ticker": "OLD", "from": "d0", "to": "d2", "factors": [], "rebase": [("d9", 500.0)]}, {"ticker": "NEW", "from": "d3", "to": "d5", "factors": []}]}
    z = record_rows(scaled, cube, have, di, D)
    ok0 = [int(v) for v in z[:3, 0]] == [500000, 500500, 501000] and int(z[0, FIELDS.index("vol")]) == 0 and [int(v) for v in z[3:, 0]] == [2003, 2004, 2005]
    huge = {"pieces": [{"ticker": "OLD", "from": "d0", "to": "d2", "factors": [], "rebase": [("d9", 1e7)]}]}
    ok0 = ok0 and int(record_rows(huge, cube, have, di, D)[0, 0]) == NULL
    print(("PASS  " if ok0 else "FAIL  ") + "the latest scale across a rename: the earlier label's prices x 500 and its volume / 500, the later label untouched; a price the store's cell cannot hold is unknown, never a wrapped number")
    if not ok0:
        raise SystemExit("rows selftest FAILED")
    split = {"pieces": [{"ticker": "TR", "from": "d0", "to": "d5", "factors": [("d4", 13.0)]}]}
    q = record_rows(split, cube, have, di, D)
    ok2 = [int(v) for v in q[:, 0]] == [1300, NULL, 1300, 1300, 1300, 1300] and [int(v) for v in q[:, FIELDS.index("vol")]] == [100, NULL, 100, 100, 100, 100] and int(q[0, FIELDS.index("h")]) == 1430
    ok3 = int(cube[2, 0, 0]) == 100                                 # the store's cube is not written to
    for name, ok in (("a joined record takes each stretch from the label that carried it, and nothing from that label's other security", ok1),
                     ("a confirmed 1-for-13 re-bases prices x13 and volume /13 before the boundary; after it nothing moves; a missing bar stays missing - the series is continuous", ok2),
                     ("the store's cube is left untouched", ok3)):
        print(("PASS  " if ok else "FAIL  ") + name)
    if not (ok1 and ok2 and ok3):
        raise SystemExit("rows selftest FAILED")


if __name__ == "__main__":
    if "--selftest-rows" in sys.argv:
        _rows_selftest()
        sys.exit(0)
    if "--selftest" in sys.argv:
        _provenance_selftest()
        sys.exit(0)
    try:
        main()
    except ingest.StoreIncomplete as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        sys.exit(2)
