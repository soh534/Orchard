"""THE ONE PIPELINE: build the single dataset the server slices on query, FROM THE DAY STORE.

Universe = THE COMPLETE MARKET — every ticker that appears in the day store (∪ survivorship-free S&P
members ∪ the commodity-ETF set, for safety). No floor, no candidate screen: the dataset IS the whole
universe. For each name: splice-repaired prices (px/o/h/l/vol/vw) + a per-day in_sp flag + full
metadata (name, sector, shares, mcap, eps, type, kind, earnings). **No universe mask is baked in** —
the SERVER applies every universe filter (S&P via in_sp; $50M via computed dollar-volume; full) at
QUERY time, so a floor change costs nothing on the data side.

Source: the day store ONLY (researchv2/daystore.py, owned by ingest.py) — one binary session file per
trading day whose int32 cells ARE the dataset's cells (same scales, same NULL, encoded once at ingest),
so this build copies rows, never re-rounds. The store is complete BY CONSTRUCTION: `ingest.sessions()`
hands over the calendar only when every session file exists and raises StoreIncomplete (naming the
holes) otherwise — the build refuses honestly instead of reaching for a file that might not be there.

Emits viz/dataset.bin + viz/dataset_manifest.json (compact scaled-int32, windowed per name, per-name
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
import pandas as pd

import daystore as ds
import dataset_meta as dm
import ingest
import sp500_universe as spu
from paths import REF

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "viz" / "dataset.bin"
MANOUT = ROOT / "viz" / "dataset_manifest.json"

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
    meta = spu._MEMBERS.copy()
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
        ref = json.loads((REF / f"{t}.json").read_text()) if (REF / f"{t}.json").exists() else {}
        if t in sp_now:
            name, sector, typ = str(meta.at[t, "Security"]), str(meta.at[t, "GICS Sector"]), "CS"
        else:
            name = ref.get("name") or t
            typ = ref.get("type")
            sector = "Commodities" if t in comm else dm._sic_sector(ref.get("sic"))
        shares, mcap = ref.get("shares"), ref.get("mcap")
        rec = {"t": t, "name": name, "sector": sector, "type": typ,
               "kind": "commodity" if t in comm else "stock",
               "shares": float(shares) if shares else None, "mcap": float(mcap) if mcap else None,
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
    mtmp.write_text(json.dumps({"dates": dates, "fields": FIELDS, "scales": SCALES, "null": NULL, "blob_len": len(blob),
                                "built": time.strftime("%Y-%m-%dT%H:%M:%S"), "members": out}))
    os.replace(mtmp, out_manifest)
    os.replace(btmp, out_bin)
    log(f"wrote {out_bin.name} ({len(blob) / 1e6:.1f} MB) + {out_manifest.name} ({len(out)} names, through {dates[-1]})")
    return {"names": len(out), "through": dates[-1], "blob_len": len(blob)}


def main():
    return build()


if __name__ == "__main__":
    try:
        main()
    except ingest.StoreIncomplete as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        sys.exit(2)
