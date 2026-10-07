"""minutes_exact.bin — the ONE binary store for 1-minute bars AS TRADED, EXACTLY AS POLYGON SENDS THEM (2026-10-02: raw, like the day
store - every split is applied by the candle layer from the security's record, so a stored cell never depends on the day it was fetched;
exact - every cell a 64-bit integer of millionths, which holds every price and volume Polygon sends (up to six decimals: sub-penny
VWAPs, fractional shares) without rounding and without a ceiling). The earlier minutes.bin held Polygon's adjustment as of each fetch,
rounded to 0.001: nothing reads it; it is removed by hand once no process on the machine still runs the code that did (a running server
must never lose its cache under it).

Same encoding family as viz/dataset.bin: scaled-int(32/64) columns in an append-only blob, plus a
sidecar JSON manifest indexing each (ticker, month) segment. Replaces the old per-ticker-month JSON
cache — ~3x smaller on disk, ~100-190x faster to read (np.frombuffer vs json.loads), and one format
across the whole app ([[favor-architectural-correctness]]: dataset.bin is the one source; this is its
minute sibling in the identical encoding, lazily grown for the sparse per-ticker access pattern).

Layout mirrors dataset.bin's real on-disk shape (a blob + a sidecar manifest, NOT a self-describing
single file): the manifest maps "TICKER|YYYY-MM" -> {off:{field:[byteOffset,count]}, start, nbytes, n,
mtime}. Lazy growth = append a month's columns to the blob (contiguous), then rewrite the small
manifest atomically. A crash between the two leaves unindexed tail bytes (harmless dead space, the
month is simply re-fetched). Blob appends are serialized by a process-global lock (the server is
threaded); the single worker process means no cross-process contention.

Every column is int64: prices o/h/l/c/vw and the volume v (shares, fractional ones included) are x 1,000,000; timestamps are
epoch-ms (Polygon's own `t`). A missing value is NULL (the cell's own minimum). The manifest states its cells and scales; a
manifest in any other format is refused, never read with this one's arithmetic.
"""

import fileio
import json
import os
import threading

import numpy as np

from paths import MINUTE as _DIR

BIN = _DIR / "minutes_exact.bin"
MAN = _DIR / "minutes_exact_manifest.json"

FIELDS = ["t", "o", "h", "l", "c", "vw", "v"]          # close is "c" here (minute rows), not dataset.bin's "px"
CELL = "<i8"
SC = {"o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "c": 1_000_000, "vw": 1_000_000, "v": 1_000_000}   # t is not scaled
NULL = -9223372036854775808
_FORMAT = {"cell": CELL, "scales": SC}


class StoreFormat(Exception):
    """The manifest on disk describes another format: its cells are not read with this one's arithmetic."""

_WLOCK = threading.RLock()


class _FileLock:
    """ONE WRITER ACROSS PROCESSES (2026-09-28): a lock file beside the blob, held for the append and the manifest update - the live
    server and a verify instance (the gate's suite) share one store. Windows: msvcrt.locking on the first byte, retried until held."""
    def __init__(self, path):
        self.path = path
        self.fh = None

    def __enter__(self):
        import time as _t
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+b")
        if os.name == "nt":
            import msvcrt
            for _ in range(600):                                    # up to a minute: a month's write takes milliseconds
                try:
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1); break
                except OSError:
                    _t.sleep(0.1)
            else:
                self.fh.close(); raise RuntimeError("the minute store's lock (%s) was not released in a minute" % self.path)
        else:
            import fcntl
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0); msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
        return False                             # ONE lock for the manifest's readers AND its writer (threaded server, single worker): Windows cannot os.replace a file another thread is holding open to read — an unlocked reader in a concurrent request made a writer's swap fail with WinError 5 and the whole /indicators request 500 (2026-08-20, two off-exchange chips of a cold ETF in flight at once). Re-entrant: the writer loads the manifest inside its own hold
_man = None
_man_mtime = None


def _seg_key(ticker, y, m):
    return f"{ticker}|{y:04d}-{m:02d}"


def _load_man():
    """The manifest, cached and reloaded when the file changes on disk. Its write time is looked at OUTSIDE the store lock (2026-10-07:
    every reader queued behind the lock for two disk checks); the file is read and the cache replaced under it, so no reader holds the
    file open while the writer swaps it. A loaded manifest is never changed afterwards - a writer reloads its own under the lock before
    adding to it - so a look handed out (Index) stays what it was."""
    global _man, _man_mtime
    try:
        mt = fileio.stat(MAN).st_mtime
    except FileNotFoundError:
        mt = None
    with _WLOCK:
        if mt is None:
            if _man is None:
                _man = dict(_FORMAT, segments={})
            return _man
        if _man is None or _man_mtime != mt:
            man = fileio.read_json(MAN)
            if {k: man.get(k) for k in _FORMAT} != _FORMAT:
                raise StoreFormat(f"{MAN} states cells {man.get('cell')} scales {man.get('scales')}, not this store's {_FORMAT}")
            _man = man
            _man_mtime = mt
        return _man


def _write_man(man):
    global _man, _man_mtime
    fileio.write_json(MAN, man)                         # atomic manifest swap
    _man = man
    _man_mtime = fileio.stat(MAN).st_mtime


def _encode_col(field, rows):
    n = len(rows)
    if field == "t":
        return np.fromiter((int(r["t"]) for r in rows), dtype=np.int64, count=n)
    vals = np.fromiter(((np.nan if r.get(field) is None else r[field]) for r in rows),
                       dtype=np.float64, count=n)                 # None -> NaN, vectorized scale+round below
    scaled = np.round(vals * SC[field])
    big = ~np.isnan(scaled) & (np.abs(scaled) >= 9.2e18)
    if big.any():
        i = int(np.flatnonzero(big)[0])
        raise ValueError(f"minute {rows[i].get('t')} {field}={vals[i]} does not fit the store's cell")
    return np.where(np.isnan(scaled), NULL, scaled).astype(np.int64)


class Index:
    """ONE LOOK AT THE STORE'S INDEX (2026-10-07): a job that reads many months asks the index once and reads them all through the look.
    A chart reading SPY's hours over eight years asked it ~600 times per request (twice a month, three candle sizes, each ask two disk
    checks under the store lock) and queued behind the live server's writes of the months its browsing fetched - 11 s a treemap step on
    the live server, 2 s on a quiet one. A look is the manifest as loaded, never changed afterwards (_load_man), so it answers as of the
    moment it was taken; the blob only grows, so every segment it names stays readable."""
    def __init__(self, man):
        self._segments = man["segments"]

    def has(self, ticker, y, m):
        return _seg_key(ticker, y, m) in self._segments

    def mtime(self, ticker, y, m):
        """The write epoch (time.time at write) of a stored segment, or None — the freshness rule
        (complete-by-write-time) lives in the caller, exactly as the old JSON stat().st_mtime did."""
        seg = self._segments.get(_seg_key(ticker, y, m))
        return seg["mtime"] if seg else None

    def read(self, ticker, y, m):
        """Decode a stored (ticker,month) segment -> list of raw bar dicts {t,o,h,l,c,vw,v} in REAL units
        (same shape polygon_minute returns), chronological. None if not stored."""
        return _decode(self._segments.get(_seg_key(ticker, y, m)))


def index():
    """The store's index as of now: one look (Index) for a whole job."""
    return Index(_load_man())


def _decode(seg):
    if seg is None:
        return None
    with open(BIN, "rb") as fh:
        fh.seek(seg["start"])
        blob = fh.read(seg["nbytes"])
    cols = {}
    for f in FIELDS:
        boff, cnt = seg["off"][f]
        cols[f] = np.frombuffer(blob, dtype=CELL, count=cnt, offset=boff - seg["start"])
    n = seg["n"]
    out = []
    for i in range(n):
        bar = {"t": int(cols["t"][i])}
        for f in ("o", "h", "l", "c", "vw", "v"):
            iv = int(cols[f][i])
            bar[f] = None if iv == NULL else iv / SC[f]
        out.append(bar)
    return out


def write_month(ticker, y, m, rows, mtime):
    """Encode raw bars (Polygon agg dicts {t,o,h,l,c,v,vw}) -> columns, APPEND to the blob, index the
    segment in the manifest (atomic). `mtime` = the write epoch the freshness rule will compare. Empty
    `rows` still records a segment (an empty month is a real, cacheable answer)."""
    cols = [(f, _encode_col(f, rows)) for f in FIELDS]   # encode outside the lock (CPU only)
    n = len(rows)
    with _WLOCK, _FileLock(BIN.with_suffix(".lock")):
        global _man, _man_mtime
        _man = None; _man_mtime = None                     # another process may have written since: the manifest is re-read under the lock
        man = _load_man()
        start = BIN.stat().st_size if BIN.exists() else 0
        off, payload, cur = {}, bytearray(), start
        for f, arr in cols:
            b = arr.tobytes()
            off[f] = [cur, len(arr)]
            payload += b
            cur += len(b)
        with open(BIN, "ab") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        man["segments"][_seg_key(ticker, y, m)] = {"n": n, "off": off, "start": start,
                                                    "nbytes": cur - start, "mtime": mtime}
        _write_man(man)


if __name__ == "__main__":   # rigged round trip in a scratch folder: Polygon's numbers come back exactly, nothing has a ceiling
    import sys
    import tempfile
    from pathlib import Path
    fails = []
    with tempfile.TemporaryDirectory() as td:
        BIN, MAN = Path(td) / "minutes_exact.bin", Path(td) / "minutes_exact_manifest.json"
        _man = None
        a = [{"t": 1759325400000, "o": 0.0076, "h": 0.0081, "l": 0.0062, "c": 0.0076, "vw": 0.005826, "v": 163469978.086955},   # sub-penny, six decimals, fractional shares
             {"t": 1759325460000, "o": 752654.88, "h": 822549600.0, "l": 744500.215, "c": 751745.0, "vw": 748398.3087, "v": 0.5},  # past the old 32-bit ceiling
             {"t": 1759325520000, "o": None, "h": None, "l": None, "c": 10.0, "vw": None, "v": None}]
        b = [{"t": 1761917400000, "o": 1.25, "h": 1.5, "l": 1.0, "c": 1.375, "vw": 1.3333, "v": 931542.582047}]
        write_month("AAA", 2025, 10, a, 1.0)
        write_month("AAA", 2025, 11, b, 2.0)
        write_month("BBB", 2025, 10, [], 3.0)
        ix = index()
        if ix.read("AAA", 2025, 10) != a or ix.read("AAA", 2025, 11) != b or ix.read("BBB", 2025, 10) != []:
            fails.append(f"round trip not exact: {ix.read('AAA', 2025, 10)}")
        if ix.read("CCC", 2025, 10) is not None or ix.mtime("CCC", 2025, 10) is not None:
            fails.append("an absent month read as present")
        if ix.mtime("AAA", 2025, 11) != 2.0:
            fails.append("a month's write time is the one it was written with")
        c = [{"t": 1759325400000, "o": 2.0, "h": 2.0, "l": 2.0, "c": 2.0, "vw": 2.0, "v": 1.0}]
        write_month("AAA", 2025, 10, c, 5.0)                     # written again after the look
        if ix.read("AAA", 2025, 10) != a or ix.mtime("AAA", 2025, 10) != 1.0 or ix.has("EEE", 2025, 10):
            fails.append("a look taken before a write answers as before it (its own segment, still readable in the grown blob)")
        write_month("EEE", 2025, 10, c, 6.0)
        ix2 = index()
        if ix2.read("AAA", 2025, 10) != c or ix2.mtime("AAA", 2025, 10) != 5.0 or not ix2.has("EEE", 2025, 10) or ix.has("EEE", 2025, 10):
            fails.append("a new look sees the writes; the old one still does not")
        try:
            write_month("DDD", 2025, 10, [{"t": 1, "o": 1e13, "h": 1.0, "l": 1.0, "c": 1.0, "vw": 1.0, "v": 1.0}], 4.0)
            fails.append("a value past the cell was stored")
        except ValueError:
            pass
        if index().has("DDD", 2025, 10):
            fails.append("a refused month was indexed")
        MAN.write_text(json.dumps({"cell": "<i4", "scales": {"o": 1000}, "segments": {}}))
        _man = None
        try:
            index()
            fails.append("a manifest in another format was read")
        except StoreFormat:
            pass
    print("minute_store selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    sys.exit(1 if fails else 0)
