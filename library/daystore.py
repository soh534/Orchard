"""THE DAY STORE — the whole US market, one binary file per session, in dataset.bin's own format.

`.local/days_exact/{date}.bin` (paths.DAYS) holds one session's whole-market grouped-daily bars: a
self-describing JSON header (the sorted ticker index + field names + scales + NULL + when it was
fetched) followed by one int64 row per ticker. The ints are EXACTLY the dataset's cells (same
cell, scales and NULL, encoded once, here), so the builder copies rows into the dataset without ever
re-rounding — the two files are one format, and a cell can be traced from Polygon's JSON to the
browser without a second encoder in between.

RAW (2026-09-22): the bars are AS TRADED - Polygon's grouped daily with adjusted=false. Every split adjustment is derived at
build time from the split feed, by security identity (library/identity.py), so a stored cell never depends on the day it was
fetched and never changes once written.

EXACT (2026-10-02): every cell is a 64-bit integer of millionths - prices in millionths of a dollar, volume in millionths of a
share - which holds every number Polygon sends (up to six decimals: sub-penny VWAPs, fractional shares) without rounding, and
every price a split adjustment makes (a serial reverse-splitter's early years at millions of dollars a share) without a ceiling.
The 32-bit store before it rounded volume to 10,000 shares (a quarter of all priced days read zero volume) and prices to 0.001;
it lived in .local/days and is removed by hand once no process on the machine runs the code that read it.

Layout:  b"ORCHDAY3" | uint32 header_len | header JSON (space-padded so the cells start 8-aligned) | int64[n_tickers, n_fields]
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

MAGIC = b"ORCHDAY3"                                # 3 = exact 64-bit cells (2026-10-02), raw bars as traded
CELL = "<i8"
FIELDS = ["px", "o", "h", "l", "vol", "vw", "n"]                     # the dataset's six + the trade count (a fact Polygon serves; the dataset ignores it)
SCALES = {"px": 1_000_000, "o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "vol": 1_000_000_000_000, "vw": 1_000_000, "n": 1}   # int = value x scale; prices in dollars; vol in MILLIONS of shares, so its int is millionths of a share
NULL = -9223372036854775808                        # the cell's own minimum: no price, volume or count is negative
_SRC = {"px": "c", "o": "o", "h": "h", "l": "l", "vol": "v", "vw": "vw", "n": "n"}   # Polygon grouped-bar key per field
CELL_LIMIT = 9.2e18                               # below the int64 maximum (9.22e18): a scaled value at or past it does not fit the cell


def encode_bars(bars):
    """Polygon grouped-daily `results` -> (tickers sorted, int64 [n, F]) — THE encoder, the only place a
    Polygon float becomes a dataset int (build_dataset copies these ints as they are). Duplicate tickers:
    the LAST bar wins (the JSON pipeline's dict semantics). A missing/None value is NULL — unknown, never zero.
    Prices: round(x * 1e6); vol: round(shares * 1e6). A value that does not fit the cell (past $9.2 trillion a
    share) is refused naming it - the session is not written, never stored as something else."""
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
    sc = np.empty_like(raw)
    for k, f in enumerate(FIELDS):
        col = raw[:, k]
        sc[:, k] = np.round(col * 1e6) if f == "vol" else np.round(col * SCALES[f])
    big = ~np.isnan(sc) & (np.abs(sc) >= CELL_LIMIT)
    if big.any():
        i, k = (int(x[0]) for x in np.nonzero(big))
        raise ValueError(f"{tickers[i]} {FIELDS[k]}={raw[i, k]} does not fit the day store's cell")
    mat = np.where(np.isnan(sc), NULL, sc).astype(np.int64)
    return tickers, mat


def write_day(date, tickers, mat, fetched=None, source="grouped", root=None):
    """Atomically write one session file. `mat` int64 [len(tickers), len(FIELDS)]."""
    root = Path(root or DAYS)
    mat = np.ascontiguousarray(mat, dtype=CELL)
    if mat.shape != (len(tickers), len(FIELDS)):
        raise ValueError(f"{date}: matrix {mat.shape} does not match {len(tickers)} tickers x {len(FIELDS)} fields")
    hdr = {"date": date, "fields": FIELDS, "scales": SCALES, "null": NULL, "tickers": list(tickers),
           "fetched": fetched or time.strftime("%Y-%m-%dT%H:%M:%S"), "source": source}
    hj = json.dumps(hdr, separators=(",", ":")).encode("utf-8")
    hj += b" " * ((-(12 + len(hj))) % 8)                             # the cells start 8-aligned after the magic and the length (JSON ignores trailing spaces)
    body = MAGIC + struct.pack("<I", len(hj)) + hj + mat.tobytes()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f"{date}.bin.tmp"
    tmp.write_bytes(body)
    os.replace(tmp, root / f"{date}.bin")


def read_day(date, root=None):
    """-> (header dict, tickers list, int64 [n, F] array). Raises FileNotFoundError / ValueError."""
    p = Path(root or DAYS) / f"{date}.bin"
    buf = p.read_bytes()
    return _decode(buf, p)


def _decode(buf, p="<bytes>"):
    if buf[:8] != MAGIC:
        raise ValueError(f"{p}: not a day-store file of this format (magic {bytes(buf[:8])!r}, expected {MAGIC!r})")
    hl = struct.unpack("<I", buf[8:12])[0]
    hdr = json.loads(buf[12:12 + hl])
    n, F = len(hdr["tickers"]), len(hdr["fields"])
    off = 12 + hl
    w = np.dtype(CELL).itemsize
    if len(buf) != off + n * F * w:
        raise ValueError(f"{p}: {len(buf)} bytes, expected {off + n * F * w} for {n} tickers x {F} fields")
    mat = np.frombuffer(buf, dtype=CELL, offset=off).reshape(n, F)
    return hdr, hdr["tickers"], mat


def sessions_present(root=None):
    """Sorted session dates that have a (complete, non-temp) day file of this format. A file of any other format is not
    present: the ingest fetches that session and overwrites it."""
    root = Path(root or DAYS)
    out = []
    for p in root.glob("????-??-??.bin"):
        with open(p, "rb") as f:
            if f.read(8) == MAGIC:
                out.append(p.stem)
    return sorted(out)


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


if __name__ == "__main__":   # rigged round-trip: encode -> write -> read is bit-exact, Polygon's numbers come back exactly, nothing has a ceiling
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
    bars.append({"T": "BIG", "o": 1.0, "h": 1.0, "l": 1.0, "c": 822549600.0, "v": 1.0, "vw": 1.0, "n": 1})          # past the old 32-bit ceiling: held
    bars.append({"T": "SUBP", "o": 0.0076, "h": 0.0081, "l": 0.0062, "c": 0.0076, "v": 163469978.086955, "vw": 0.005826, "n": 3})   # six decimals, fractional shares
    bars.append({"T": "FEW", "o": 751000.0, "h": 752654.88, "l": 744500.215, "c": 751745.0, "v": 3127.0, "vw": 748398.3087, "n": 900})   # a few thousand shares
    bars.append({"T": None, "c": 1.0})                                                                          # no symbol -> dropped
    tk, mat = encode_bars(bars)
    if tk != sorted(set(b["T"] for b in bars if b.get("T"))):
        fails.append("ticker index is not the sorted unique set")
    if mat.dtype != np.int64:
        fails.append(f"cells are {mat.dtype}, not int64")
    i1 = tk.index("T0001")
    if mat[i1, FIELDS.index("px")] != 9_999_000 or mat[i1, FIELDS.index("vol")] != 10_000_000_000:
        fails.append(f"duplicate ticker: last bar did not win ({mat[i1]})")
    if mat[tk.index("BIG"), FIELDS.index("px")] != 822_549_600_000_000:
        fails.append("a price past the old ceiling was not held")
    if mat[tk.index("T0000"), FIELDS.index("vw")] != NULL or mat[tk.index("T0002"), FIELDS.index("vw")] != 2_500_000:
        fails.append("None vw did not become NULL / present vw mis-scaled")
    if mat[tk.index("T0005"), FIELDS.index("n")] != 5:
        fails.append("trade count n not stored as-is")
    for b in bars:                                                     # every cell reads back as Polygon's own number, in the store's units
        if b.get("T") in ("SUBP", "FEW", "BIG"):
            r = mat[tk.index(b["T"])]
            got = {f: (None if r[k] == NULL else int(r[k]) / (1e6 if f == "vol" else SCALES[f])) for k, f in enumerate(FIELDS)}   # volume read in shares: millionths of a share / 1e6
            want = {f: b.get(_SRC[f]) for f in FIELDS}
            if got != want:
                fails.append(f"{b['T']} does not read back exactly: {got} vs {want}")
    try:
        encode_bars([{"T": "HUGE", "o": 1.0, "h": 1.0, "l": 1.0, "c": 1e13, "v": 1.0, "vw": 1.0, "n": 1}])
        fails.append("a value past the cell was encoded")
    except ValueError:
        pass
    with tempfile.TemporaryDirectory() as td:
        write_day("2020-01-02", tk, mat, fetched="2020-01-02T20:00:00", root=td)
        hdr, tk2, mat2 = read_day("2020-01-02", root=td)
        if tk2 != tk or not np.array_equal(mat, mat2) or mat2.dtype != np.int64:
            fails.append("write/read round trip is not bit-exact")
        if hdr["fetched"] != "2020-01-02T20:00:00" or hdr["scales"] != SCALES or hdr["null"] != NULL:
            fails.append(f"header lost facts: {hdr.get('fetched')} {hdr.get('scales')}")
        if (12 + struct.unpack("<I", (Path(td) / "2020-01-02.bin").read_bytes()[8:12])[0]) % 8:
            fails.append("the cells do not start 8-aligned")
        if sessions_present(td) != ["2020-01-02"]:
            fails.append(f"sessions_present: {sessions_present(td)}")
        (Path(td) / "2020-01-03.bin.tmp").write_bytes(b"junk")
        if sessions_present(td) != ["2020-01-02"] or clean_temps(td) != 1 or list(Path(td).glob("*.tmp")):
            fails.append("temp file counted as a session / not cleaned")
        old = (Path(td) / "2020-01-02.bin").read_bytes()
        (Path(td) / "2020-01-06.bin").write_bytes(b"ORCHDAY2" + old[8:])            # another format, otherwise whole: not present, not read
        if "2020-01-06" in sessions_present(td):
            fails.append("a file of another format counted as present")
        try:
            read_day("2020-01-06", root=td)
            fails.append("a file of another format decoded")
        except ValueError:
            pass
        (Path(td) / "2020-01-03.bin").write_bytes(MAGIC + b"\x00" * 20)
        try:
            read_day("2020-01-03", root=td)
            fails.append("a torn file decoded")
        except (ValueError, json.JSONDecodeError):
            pass
    print("daystore selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    sys.exit(1 if fails else 0)
