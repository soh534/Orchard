"""THE DAY STORE — the whole US market, one binary file per session, in dataset.bin's own format.

`.local/days/{date}.bin` (paths.DAYS) holds one session's whole-market grouped-daily bars: a
self-describing JSON header (the sorted ticker index + field names + scales + NULL + when it was
fetched) followed by one int32 row per ticker. The ints are EXACTLY dataset.bin's cells (same
scales, same NULL, encoded once, here), so the builder copies rows into the dataset without ever
re-rounding — the two files are one format, and a cell can be traced from Polygon's JSON to the
browser without a second encoder in between.

RAW (2026-09-22): the bars are AS TRADED - Polygon's grouped daily with adjusted=false. Every split adjustment is derived at
build time from the split feed, by security identity (library/identity.py), so a stored cell never depends on the day it was
fetched and never changes once written. ORCHDAY1 files (adjusted bars) are not store files any more: sessions_present ignores
them and the ingest re-fetches those sessions raw.

Layout:  b"ORCHDAY2" | uint32 header_len | header JSON (space-padded to 4 bytes) | int32[n_tickers, n_fields]
Header:  {"date", "fields", "scales", "null", "tickers", "fetched", "source"}

Every write is ATOMIC (temp + os.replace): a reader never sees a torn session file, and an
interrupted sync leaves only complete files behind. This module is the format only — pure
encode/decode/read/write, no network; ingest.py owns what must exist and fetches it.
"""

import json
import os
import struct
import time
from pathlib import Path

import numpy as np

from paths import DAYS

MAGIC = b"ORCHDAY2"                                # 2 = RAW bars, as traded (2026-09-22); an ORCHDAY1 file holds split-ADJUSTED bars in the scale of its fetch day and is not a store file any more
OLD_MAGIC = b"ORCHDAY1"
FIELDS = ["px", "o", "h", "l", "vol", "vw", "n"]                     # dataset.bin's six + the trade count (a fact Polygon serves; the dataset ignores it)
SCALES = {"px": 1000, "o": 1000, "h": 1000, "l": 1000, "vol": 100, "vw": 1000, "n": 1}   # int = value x scale; vol int = MILLIONS of shares x 100 (i.e. shares / 1e4)
NULL = -2147483648
_SRC = {"px": "c", "o": "o", "h": "h", "l": "l", "vol": "v", "vw": "vw", "n": "n"}   # Polygon grouped-bar key per field
_INT_MAX = 2147483647


def encode_bars(bars):
    """Polygon grouped-daily `results` -> (tickers sorted, int32 [n, F]) — THE encoder, the only place a
    Polygon float becomes a dataset int (build_dataset copies these ints as they are). Duplicate tickers:
    the LAST bar wins (the JSON pipeline's dict semantics). A missing/None value, or one that does not fit
    an int32 after scaling (a vendor-side garbage price of $822M exists), is NULL — unknown, never zero.
    Prices: round(x*1000); vol: round(shares/1e4) — identical arithmetic to the retired JSON build, so a
    converted store reproduces its dataset bit for bit."""
    by = {}
    for b in bars:
        t = b.get("T")
        if t:
            by[t] = b
    tickers = sorted(by)
    n = len(tickers)
    raw = np.full((n, len(FIELDS)), np.nan)
    for i, t in enumerate(tickers):
        b = by[t]
        for k, f in enumerate(FIELDS):
            v = b.get(_SRC[f])
            if v is not None:
                raw[i, k] = v
    with np.errstate(invalid="ignore", over="ignore"):
        sc = np.empty_like(raw)
        for k, f in enumerate(FIELDS):
            col = raw[:, k]
            sc[:, k] = np.round(col / 1e4) if f == "vol" else np.round(col * SCALES[f])
        mat = np.where(np.isnan(sc) | (np.abs(sc) > _INT_MAX), NULL, sc).astype(np.int32)
    return tickers, mat


def write_day(date, tickers, mat, fetched=None, source="grouped", root=None):
    """Atomically write one session file. `mat` int32 [len(tickers), len(FIELDS)]."""
    root = Path(root or DAYS)
    mat = np.ascontiguousarray(mat, dtype=np.int32)
    if mat.shape != (len(tickers), len(FIELDS)):
        raise ValueError(f"{date}: matrix {mat.shape} does not match {len(tickers)} tickers x {len(FIELDS)} fields")
    hdr = {"date": date, "fields": FIELDS, "scales": SCALES, "null": NULL, "tickers": list(tickers),
           "fetched": fetched or time.strftime("%Y-%m-%dT%H:%M:%S"), "source": source}
    hj = json.dumps(hdr, separators=(",", ":")).encode("utf-8")
    hj += b" " * ((-len(hj)) % 4)                                    # keep the int32 block 4-aligned (JSON ignores trailing spaces)
    body = MAGIC + struct.pack("<I", len(hj)) + hj + mat.tobytes()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f"{date}.bin.tmp"
    tmp.write_bytes(body)
    os.replace(tmp, root / f"{date}.bin")


def read_day(date, root=None):
    """-> (header dict, tickers list, int32 [n, F] array). Raises FileNotFoundError / ValueError."""
    p = Path(root or DAYS) / f"{date}.bin"
    buf = p.read_bytes()
    return _decode(buf, p)


def _decode(buf, p="<bytes>"):
    if buf[:8] == OLD_MAGIC:
        raise ValueError(f"{p}: an adjusted-era day file (ORCHDAY1) - the store is raw since 2026-09-22; this session is re-fetched")
    if buf[:8] != MAGIC:
        raise ValueError(f"{p}: not a day-store file (bad magic)")
    hl = struct.unpack("<I", buf[8:12])[0]
    hdr = json.loads(buf[12:12 + hl])
    n, F = len(hdr["tickers"]), len(hdr["fields"])
    off = 12 + hl
    if len(buf) != off + n * F * 4:
        raise ValueError(f"{p}: {len(buf)} bytes, expected {off + n * F * 4} for {n} tickers x {F} fields")
    mat = np.frombuffer(buf, dtype=np.int32, offset=off).reshape(n, F)
    return hdr, hdr["tickers"], mat


def sessions_present(root=None):
    """Sorted session dates that have a (complete, non-temp) RAW day file. An adjusted-era file (ORCHDAY1) is not present: the
    ingest re-fetches that session raw and overwrites it - a machine converts itself on its first sync after the change."""
    root = Path(root or DAYS)
    out = []
    for p in root.glob("????-??-??.bin"):
        with open(p, "rb") as f:
            if f.read(8) == MAGIC:
                out.append(p.stem)
    return sorted(out)


def adjusted_era_files(root=None):
    """The ORCHDAY1 files still on disk (each replaced as its session is re-fetched raw) - a visible count for the status."""
    root = Path(root or DAYS)
    n = 0
    for p in root.glob("????-??-??.bin"):
        with open(p, "rb") as f:
            if f.read(8) == OLD_MAGIC:
                n += 1
    return n


def clean_temps(root=None):
    """Remove leftover .tmp files (an interrupted write); returns how many."""
    n = 0
    for p in Path(root or DAYS).glob("*.bin.tmp"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def all_tickers(root=None, dates=None):
    """The union of ticker symbols over the store (Polygon's own form, e.g. BRK.B) — read from the headers."""
    root = Path(root or DAYS)
    seen = set()
    for d in (dates or sessions_present(root)):
        hdr, tk, _ = read_day(d, root)
        seen.update(tk)
    return sorted(seen)


if __name__ == "__main__":   # rigged round-trip: encode -> write -> read is bit-exact, incl. NULLs, dups, overflow
    import sys
    import tempfile
    fails = []
    rng = np.random.default_rng(7)
    bars = []
    for i in range(3000):
        t = f"T{i:04d}"
        bars.append({"T": t, "o": round(float(rng.uniform(1, 500)), 3), "h": 5.0, "l": 1.0, "c": 3.141,
                     "v": float(rng.integers(0, 5_000_000_000)), "vw": None if i % 7 == 0 else 2.5, "n": int(i)})
    bars.append({"T": "T0001", "o": 9.999, "h": 9.999, "l": 9.999, "c": 9.999, "v": 10000.0, "vw": 9.999, "n": 1})   # duplicate: last wins
    bars.append({"T": "BIG", "o": 1.0, "h": 1.0, "l": 1.0, "c": 822549600.0, "v": 1.0, "vw": 1.0, "n": 1})          # $822M close does not fit -> NULL
    bars.append({"T": None, "c": 1.0})                                                                          # no symbol -> dropped
    tk, mat = encode_bars(bars)
    if tk != sorted(set(b["T"] for b in bars if b.get("T"))):
        fails.append("ticker index is not the sorted unique set")
    i1 = tk.index("T0001")
    if mat[i1, FIELDS.index("px")] != 9999 or mat[i1, FIELDS.index("vol")] != 1:
        fails.append(f"duplicate ticker: last bar did not win ({mat[i1]})")
    if mat[tk.index("BIG"), FIELDS.index("px")] != NULL:
        fails.append("overflowing price did not become NULL")
    if mat[tk.index("T0000"), FIELDS.index("vw")] != NULL or mat[tk.index("T0002"), FIELDS.index("vw")] != 2500:
        fails.append("None vw did not become NULL / present vw mis-scaled")
    if mat[tk.index("T0005"), FIELDS.index("n")] != 5:
        fails.append("trade count n not stored as-is")
    with tempfile.TemporaryDirectory() as td:
        write_day("2020-01-02", tk, mat, fetched="2020-01-02T20:00:00", root=td)
        hdr, tk2, mat2 = read_day("2020-01-02", root=td)
        if tk2 != tk or not np.array_equal(mat, mat2) or mat2.dtype != np.int32:
            fails.append("write/read round trip is not bit-exact")
        if hdr["fetched"] != "2020-01-02T20:00:00" or hdr["scales"] != SCALES or hdr["null"] != NULL:
            fails.append(f"header lost facts: {hdr.get('fetched')} {hdr.get('scales')}")
        if sessions_present(td) != ["2020-01-02"]:
            fails.append(f"sessions_present: {sessions_present(td)}")
        (Path(td) / "2020-01-03.bin.tmp").write_bytes(b"junk")
        if sessions_present(td) != ["2020-01-02"] or clean_temps(td) != 1 or list(Path(td).glob("*.tmp")):
            fails.append("temp file counted as a session / not cleaned")
        (Path(td) / "2020-01-03.bin").write_bytes(b"ORCHDAY1" + b"\x00" * 20)
        try:
            read_day("2020-01-03", root=td)
            fails.append("a torn file decoded")
        except (ValueError, json.JSONDecodeError):
            pass
    print("daystore selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    sys.exit(1 if fails else 0)
