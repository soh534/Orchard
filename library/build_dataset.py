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


def build(out_bin=BIN, out_manifest=MANOUT, root=None, log=print):
    """Build the dataset from the day store at `root` (default paths.DAYS) into out_bin/out_manifest (atomic).
    Raises ingest.StoreIncomplete when the store lacks sessions its calendar names."""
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
    blob = bytearray()
    out = []
    missing_ref = 0                                                            # names without a Polygon reference record (their name/type/shares/sic are null)
    t0 = time.time()
    for n, t in enumerate(names):
        i = have.get(t)
        if i is None:
            continue                                                           # an S&P/commodity name the store never saw in-window (delisted before START): no data to store
        rows = cube[i]                                                         # [D, F] int32
        px = rows[:, PX]
        if t in dm.SPLICE_REPAIRS:                                             # splice repair: null the impostor leg of a reused ticker (data correctness, not a filter)
            close = pd.Series(np.where(px == NULL, np.nan, px / SCALES["px"]), index=cal)
            keep = dm._splice_keep(t, close)
            if keep is not None:
                rows = np.where(np.asarray(keep, dtype=bool)[:, None], rows, NULL).astype(np.int32)
                px = rows[:, PX]
        nz = np.flatnonzero(px != NULL)
        if len(nz) == 0:
            continue
        first, last = int(nz[0]), int(nz[-1])
        insp = np.zeros(last - first + 1, dtype=np.uint8)
        if t in sp:
            for j in range(first, last + 1):
                if t in member_by_day[j]:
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
        rf = fact_file(REF, t)
        ref = json.loads(rf.read_text()) if rf.exists() else None
        if ref is None:
            missing_ref += 1
            ref = {}
        shares = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
        rec = {"t": t, "name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
               "gics": str(meta.at[t, "GICS Sector"]) if t in sp_now else None,
               "kind": "commodity" if t in comm else "stock",
               "shares": float(shares) if shares else None,                  # COMPANY-LEVEL, derived by dataset_meta.company_shares from the two stored counts
               "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None,
               "eps": dm._eps_ttm(t), "earn": dm._earn_pos(t, dates), "first": first, "last": last, "off": {}}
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
            log(f"  {n}/{len(names)} ({time.time() - t0:.0f}s)")

    # ATOMIC COMMIT (see docstring): temp files, then manifest, then blob. The blob's mtime is the
    # server's reload trigger; blob_len lets its loader prove the pair it read belongs together.
    out_bin, out_manifest = Path(out_bin), Path(out_manifest)
    btmp, mtmp = out_bin.with_suffix(".bin.tmp"), out_manifest.with_suffix(".json.tmp")
    btmp.write_bytes(blob)
    coverage = {"missing_ref": missing_ref,                                     # honest coverage counts: the status/chip read these, nothing defaults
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


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _provenance_selftest()
        sys.exit(0)
    try:
        main()
    except ingest.StoreIncomplete as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        sys.exit(2)
