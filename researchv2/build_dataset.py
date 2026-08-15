"""THE ONE PIPELINE: build the single dataset the server slices on query.

Universe = THE COMPLETE MARKET — every ticker that appears in the whole-market grouped cache
(∪ survivorship-free S&P members ∪ the commodity-ETF set, for safety). No floor, no candidate
screen: the dataset IS the whole universe. For each name: RAW, splice-repaired prices
(o/h/l/c/v/vw) + a per-day in_sp flag + full metadata (name, sector, shares, mcap, eps, type,
kind, earnings). **No universe mask is baked in** — the SERVER applies every universe filter
(S&P via in_sp; $50M via computed dollar-volume; full) at QUERY time, so a floor change costs
nothing on the data side.

Fidelity: prices come from the trusted per-ticker aggs cache where it exists (identical to
what data.js uses, split adjustments included), else from the whole-market grouped cache.
Splice / earnings / EPS / sector reuse polygon_build's helpers — no duplicated logic.

Emits viz/dataset.bin + viz/dataset_manifest.json (compact scaled-int32, windowed per name,
per-name byte offsets). data.js is retired into this once the S&P slice is verified to
reproduce it to the penny.
"""

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

import polygon_build as pb
import sp500_universe as spu
from paths import AGGS, REF

ROOT = Path(__file__).resolve().parent.parent
GROUPED = ROOT / ".local" / "grouped"
BIN = ROOT / "viz" / "dataset.bin"
MANOUT = ROOT / "viz" / "dataset_manifest.json"

FIELDS = ["px", "o", "h", "l", "vol", "vw"]
DFCOL = {"px": "c", "o": "o", "h": "h", "l": "l", "vol": "v", "vw": "vw"}
NULL = -2147483648
COMMODITIES = ["GLD", "IAU", "SLV", "CPER", "PPLT", "PALL", "DBB", "USO", "BNO", "UNG",
               "UGA", "DBA", "CORN", "WEAT", "SOYB", "CANE", "DBC", "PDBC"]


def main():
    cal = pb._spy_calendar().index
    cal = cal[cal >= pd.Timestamp(pb.START)]
    dates = [d.strftime("%Y-%m-%d") for d in cal]
    D = len(dates)
    di = {d: i for i, d in enumerate(dates)}

    sp = set(spu.universe())                                    # dash-form, survivorship-free S&P (kept for in_sp + any delisted member)
    comm = set(COMMODITIES)
    aggs_set = {p.stem for p in AGGS.glob("*.json")}           # names with a trusted per-ticker price file

    meta = pb._MEMBERS.copy()
    meta["sym"] = meta["Symbol"].str.replace(".", "-", regex=False)
    meta = meta.set_index("sym")
    sp_now = set(meta.index)
    member_by_day = [spu.members_asof(d) for d in cal]          # frozensets (dash-form) per day

    # ONE pass over the whole-market grouped cache: DISCOVER every ticker (the complete universe)
    # AND fill o/h/l/c/v/vw for those lacking a trusted aggs file. gmat is allocated lazily, so only
    # the grouped-derived names cost RAM; aggs names are read per-ticker in the build loop below.
    seen = set()
    gmat = {}
    for d in dates:
        j = di[d]
        for b in json.loads((GROUPED / f"{d}.json").read_text()):
            s = b.get("T")
            if not s:
                continue
            t = s.replace(".", "-")
            seen.add(t)
            if t in aggs_set:
                continue                                       # a trusted aggs file will supply this name
            g = gmat.get(t)
            if g is None:
                g = gmat[t] = {k: np.full(D, np.nan) for k in ("o", "h", "l", "c", "v", "vw")}
            for k in ("o", "h", "l", "c", "v", "vw"):
                val = b.get(k)
                if val is not None:
                    g[k][j] = val
    names = sorted(seen | sp | comm)
    print(f"{len(names)} names (complete market: {len(seen)} grouped ∪ {len(sp)} S&P ∪ {len(comm)} commodity); "
          f"{len(gmat)} grouped-filled, {len(names) - len(gmat)} from trusted aggs or empty x {D} sessions", flush=True)

    blob = bytearray()
    out = []
    t0 = time.time()
    for n, t in enumerate(names):
        if t in aggs_set:
            df = pb._aggs_series(t)
            if df is None:
                continue
            df = df.reindex(cal)
            series = {k: df[k].to_numpy(dtype=float) for k in ("o", "h", "l", "c", "v", "vw")}
        else:
            series = gmat.get(t)
            if series is None:
                continue                                       # an S&P name with neither an aggs file nor grouped bars in-window (delisted before START): no data to store
        # splice repair: null the impostor leg of a reused ticker (data correctness, not a filter)
        keep = pb._splice_keep(t, pd.Series(series["c"], index=cal))
        if keep is not None:
            km = np.asarray(keep, dtype=bool)
            for k in series:
                series[k] = np.where(km, series[k], np.nan)
        c = series["c"]
        nz = np.where(~np.isnan(c))[0]
        if len(nz) == 0:
            continue
        first, last = int(nz[0]), int(nz[-1])
        insp = np.zeros(D, dtype=np.uint8)
        for j in range(first, last + 1):
            if t in member_by_day[j]:
                insp[j] = 1
        ref = json.loads((REF / f"{t}.json").read_text()) if (REF / f"{t}.json").exists() else {}
        if t in sp_now:
            name, sector, typ = str(meta.at[t, "Security"]), str(meta.at[t, "GICS Sector"]), "CS"
        else:
            name = ref.get("name") or t
            typ = ref.get("type")
            sector = "Commodities" if t in comm else pb._sic_sector(ref.get("sic"))
        shares, mcap = ref.get("shares"), ref.get("mcap")
        rec = {"t": t, "name": name, "sector": sector, "type": typ,
               "kind": "commodity" if t in comm else "stock",
               "shares": float(shares) if shares else None, "mcap": float(mcap) if mcap else None,
               "eps": pb._eps_ttm(t), "earn": pb._earn_pos(t, dates), "first": first, "last": last, "off": {}}
        for fld in FIELDS:
            arr = series[DFCOL[fld]][first:last + 1]
            with np.errstate(invalid="ignore", over="ignore"):
                sc = np.round(arr / 1e4) if fld == "vol" else np.round(arr * 1000)
                ia = np.where(np.isnan(sc) | (np.abs(sc) > 2147483647), NULL, sc).astype(np.int32)
            rec["off"][fld] = [len(blob), int(ia.size)]
            blob += ia.tobytes()
        rec["off"]["in_sp"] = [len(blob), last - first + 1]
        blob += insp[first:last + 1].tobytes()
        pad = (-len(blob)) % 4
        if pad:
            blob += b"\x00" * pad
        out.append(rec)
        if n % 500 == 0:
            print(f"  {n}/{len(names)} ({time.time() - t0:.0f}s)", flush=True)

    BIN.write_bytes(blob)
    MANOUT.write_text(json.dumps({"dates": dates, "fields": FIELDS,
                                  "scales": {"px": 1000, "o": 1000, "h": 1000, "l": 1000, "vol": 100, "vw": 1000},
                                  "null": NULL, "members": out}))
    print(f"wrote {BIN.name} ({len(blob) / 1e6:.1f} MB) + {MANOUT.name} ({len(out)} names)", flush=True)


if __name__ == "__main__":
    main()
