"""Serve consistent universe SLICES from the one dataset (viz/dataset.bin + manifest).

The dataset stores FACTS only — raw splice-repaired prices + the in_sp flag (external
index membership). Every universe is a FILTER computed here, at query time, and cached;
the cache is dropped whenever the dataset file changes (dirty). This is the single source
of truth; the browser is a pure consumer that asks for a universe and receives exactly
that slice — a name's prices are present only on the days it belongs to the requested
universe (whole-universe slice, never per-ticker).

Wire format of a slice: [uint32 manifest-length][manifest JSON][concatenated int32 bins],
i.e. the same compact encoding the browser already decodes, restricted + universe-masked.
"""

import json
import struct
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BIN = HERE / "dataset.bin"
MAN = HERE / "dataset_manifest.json"

LOOK = 63          # trailing sessions for the dollar-volume median
MIN_OBS = 30       # need this many observed sessions to judge liquidity

_ds = {"mtime": None}
_slice_cache = {}   # (kind, floor) -> slice bytes, valid for the loaded dataset mtime
_mask_cache = {}    # (ticker, floor) -> the EXPANDED per-window bool mask, valid for the loaded dataset mtime


def _load():
    """Load (or reload on change) the dataset; a change drops all filter caches. The builder commits
    manifest-then-blob atomically and stamps blob_len in the manifest; a read that lands between the
    two replacements (or on a foreign/partial pair) fails the length check and is retried briefly —
    never cached, so a torn moment can't become a permanently wrong dataset in memory."""
    mt = BIN.stat().st_mtime
    if _ds.get("mtime") == mt:
        return _ds
    for attempt in range(10):
        man = json.loads(MAN.read_text())
        buf = BIN.read_bytes()
        mt = BIN.stat().st_mtime
        if man.get("blob_len") == len(buf):
            break
        time.sleep(0.2)                                          # the builder is mid-commit: manifest replaced, blob not yet
    else:
        raise RuntimeError(f"dataset.bin ({len(buf)} B) does not match its manifest (blob_len={man.get('blob_len')}) — rebuild in progress or an incomplete build")
    _ds.clear()
    _ds.update(mtime=mt, buf=buf, recs=man["members"], dates=man["dates"],
               scales=man["scales"], null=man["null"], fields=man["fields"])
    _slice_cache.clear()
    _mask_cache.clear()
    return _ds


def _ints(ds, m, name):
    off, ln = m["off"][name]
    return np.frombuffer(ds["buf"][off:off + ln * 4], dtype=np.int32)


def _bytes(ds, m, name):
    off, ln = m["off"][name]
    return np.frombuffer(ds["buf"][off:off + ln], dtype=np.uint8)


def _expanded_mask(ds, m, floor):
    """Per-window uint8: 1 where the trailing-63-session MEDIAN dollar-volume >= floor.
    Computed from stored volume × price — never stored (a derivation, not a fact)."""
    NULL = ds["null"]
    pxr, volr = _ints(ds, m, "px"), _ints(ds, m, "vol")
    px = np.where(pxr == NULL, np.nan, pxr / ds["scales"]["px"])
    vol = np.where(volr == NULL, np.nan, volr / ds["scales"]["vol"])   # millions of shares
    dv = px * vol * 1e6                                                 # dollars traded that day
    med = pd.Series(dv).rolling(LOOK, min_periods=MIN_OBS).median().to_numpy()
    return (med >= floor).astype(np.uint8)


def umask(ds, m, kind, floor):
    """Per-window boolean membership mask for one record in a universe — the ONE place universe
    membership is decided, shared by slice-serving AND the derivation layer so they can't drift."""
    w = m["last"] - m["first"] + 1
    if kind == "full":
        return np.ones(w, dtype=bool)
    if kind == "sp500":
        return _bytes(ds, m, "in_sp").astype(bool)
    # expanded = the "what's growing" cross-asset detector universe:
    #   - STOCKS (common stock, ADR): liquid — trailing-63d median $-vol >= floor. The floor is how
    #     ~24k listings sift down to the ones that matter; it is a STOCK rule.
    #   - COMMODITY ETFs: members over their whole life, by the curated fact kind == "commodity"
    #     (build_dataset's hand-picked set — grains, metals, energy — chosen to REPRESENT asset
    #     classes, exactly regardless of ETF liquidity). Gating them on the stock floor was a
    #     category error: CORN (~$6M/day), SOYB, CANE, CPER, DBB, UGA silently vanished from the
    #     cross-asset map the set exists for, and WEAT/PALL flickered in and out day by day.
    #   Leveraged / index / thematic ETFs (AAPU, ARKK, AGG, ...) are EXCLUDED: they have no honest
    #   eps, so they pollute the sector-median P/E (and every cross-sectional derivation).
    # This is the TYPE filter the curated static build applied, now living server-side in the ONE
    # umask so /universe slices and /derive pools can never diverge.
    #
    # MEMOIZED: this is the only costly membership path (a trailing-63d rolling-median $-volume), and
    # it is recomputed for all 24k records on every /universe slice AND every /derive pool-build. Left
    # uncached it dominates a cold expanded compute (~4.5s) — and that pool-build runs before the
    # instrumented progress loop, so the "computing" bar sits frozen through it. Cache per dataset
    # version (cleared in _load on mtime change) so the median is paid once, then reused as a dict hit.
    ck = (m["t"], float(floor))
    hit = _mask_cache.get(ck)
    if hit is not None:
        return hit
    if m.get("kind") == "commodity":
        mask = np.ones(w, dtype=bool)                              # curated membership: the whole life the dataset holds
    elif m.get("type") in ("CS", "ADRC"):
        mask = _expanded_mask(ds, m, floor).astype(bool)          # stocks: the liquidity floor, per day
    else:
        mask = np.zeros(w, dtype=bool)
    _mask_cache[ck] = mask
    return mask


def _build_wire(ds, items):
    """Encode (record, per-window boolean mask) pairs into the compact wire the browser decodes:
    [uint32 manifest-length][manifest JSON][concatenated int32 bins]. A day where mask is False
    reads NULL. The ONE encoder — shared by universe slices and named-series requests."""
    NULL, FIELDS = ds["null"], ds["fields"]
    blob = bytearray()
    members = []
    for m, mask in items:
        rec = {k: m[k] for k in ("t", "name", "sector", "type", "kind", "shares", "mcap", "eps", "earn", "first", "last")}
        rec["off"] = {}
        for fld in FIELDS:
            a = _ints(ds, m, fld).copy()
            a[~mask] = NULL
            rec["off"][fld] = [len(blob), len(a)]
            blob += a.tobytes()
        members.append(rec)
    man = {"dates": ds["dates"], "fields": FIELDS, "scales": ds["scales"], "null": NULL, "members": members}
    mj = json.dumps(man).encode("utf-8")
    mj += b" " * ((-len(mj)) % 4)                                      # pad the manifest to a 4-byte boundary so the int32 bins that follow start 4-aligned for the browser's Int32Array views (JSON ignores trailing spaces)
    return struct.pack("<I", len(mj)) + mj + bytes(blob)


def slice_universe(kind="sp500", floor=50e6, progress=None):
    """Return the compact wire blob for a universe. kind: sp500 | expanded | full.
    `progress(done, total)` (optional) is called through the membership loop so a cold slice — whose
    expanded umask cost (~4.4s) is paid BEFORE the first response byte — can report a real bar over
    that time-to-first-byte, instead of the download bytes-bar sitting frozen at 0. Kept as a callback
    so this module stays pure slicing; serve.py binds it to the /progress registry."""
    ds = _load()
    ckey = (kind, float(floor))
    if ckey in _slice_cache:
        return _slice_cache[ckey]
    items = []
    recs = ds["recs"]
    N = len(recs)
    for k, m in enumerate(recs):
        if progress is not None and (k & 255) == 0:
            progress(k, N)
        mask = umask(ds, m, kind, floor)
        if mask.any():                                                 # in this universe on at least one day
            items.append((m, mask))
    resp = _build_wire(ds, items)
    _slice_cache[ckey] = resp
    return resp


def slice_names(tickers):
    """Compact wire for specific tickers, UNMASKED (raw full-window series) — benchmarks (SPY, RSP)
    and on-demand names. Raw facts, served straight from the dataset; NOT part of any universe."""
    ds = _load()
    want = {t.upper().replace(".", "-") for t in tickers}
    items = []
    for m in ds["recs"]:
        if m["t"] in want:
            w = m["last"] - m["first"] + 1
            items.append((m, np.ones(w, dtype=bool)))
    return _build_wire(ds, items)


if __name__ == "__main__":   # smoke test
    import time
    for kind in ("sp500", "expanded", "full"):
        t0 = time.time()
        b = slice_universe(kind)
        n = json.loads(b[4:4 + struct.unpack("<I", b[:4])[0]])
        print(f"{kind:9} {len(n['members'])} names, {len(b)/1e6:.1f} MB, {time.time()-t0:.2f}s")
