"""minutes_raw.bin — the ONE binary store for 1-minute bars AS TRADED (2026-10-02: raw, like the day store - every split is applied
by the candle layer from the security's record, so a stored cell never depends on the day it was fetched). The earlier minutes.bin held
Polygon's adjustment as of each fetch: nothing reads it; it is removed by hand once no process on the machine still runs the code that
did (a running server must never lose its cache under it).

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

Prices o/h/l/c/vw are int32 x1000 (0.001 resolution, same as dataset.bin); volume is int64 x100 (raw
minute shares can be large and fractional — int64 avoids overflow, x100 keeps 2dp); timestamps are
int64 epoch-ms (Polygon's own `t`). A missing value is the type's NULL sentinel.
"""

import json
import os
import threading

import numpy as np

from paths import MINUTE as _DIR

BIN = _DIR / "minutes_raw.bin"
MAN = _DIR / "minutes_raw_manifest.json"

FIELDS = ["t", "o", "h", "l", "c", "vw", "v"]          # close is "c" here (minute rows), not dataset.bin's "px"
DT = {"t": "<i8", "o": "<i4", "h": "<i4", "l": "<i4", "c": "<i4", "vw": "<i4", "v": "<i8"}
SC = {"o": 1000, "h": 1000, "l": 1000, "c": 1000, "vw": 1000, "v": 100}   # t is not scaled
NULL32 = -2147483648
NULL64 = -9223372036854775808
_NULL = {f: (NULL64 if DT[f] == "<i8" else NULL32) for f in FIELDS}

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
    """The manifest, cached and reloaded when the file changes on disk. Under the store lock: no reader holds
    the file open while the writer swaps it."""
    global _man, _man_mtime
    with _WLOCK:
        if not MAN.exists():
            if _man is None:
                _man = {"segments": {}}
            return _man
        mt = MAN.stat().st_mtime
        if _man is None or _man_mtime != mt:
            _man = json.loads(MAN.read_text())
            _man_mtime = mt
        return _man


def _write_man(man):
    global _man, _man_mtime
    tmp = MAN.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(man))
    os.replace(tmp, MAN)                               # atomic manifest swap
    _man = man
    _man_mtime = MAN.stat().st_mtime


def _encode_col(field, rows):
    dtype = np.int64 if DT[field] == "<i8" else np.int32
    n = len(rows)
    if field == "t":
        return np.fromiter((int(r["t"]) for r in rows), dtype=np.int64, count=n)
    sc, null = SC[field], _NULL[field]
    vals = np.fromiter(((np.nan if r.get(field) is None else r[field]) for r in rows),
                       dtype=np.float64, count=n)                 # None -> NaN, vectorized scale+round below
    scaled = np.round(vals * sc)
    return np.where(np.isnan(scaled), null, scaled).astype(dtype)


def has_segment(ticker, y, m):
    return _seg_key(ticker, y, m) in _load_man()["segments"]


def segment_mtime(ticker, y, m):
    """The write epoch (time.time at write) of a stored segment, or None — the freshness rule
    (complete-by-write-time) lives in the caller, exactly as the old JSON stat().st_mtime did."""
    seg = _load_man()["segments"].get(_seg_key(ticker, y, m))
    return seg["mtime"] if seg else None


def read_month(ticker, y, m):
    """Decode a stored (ticker,month) segment -> list of raw bar dicts {t,o,h,l,c,vw,v} in REAL units
    (same shape polygon_minute returns), chronological. None if not stored."""
    seg = _load_man()["segments"].get(_seg_key(ticker, y, m))
    if seg is None:
        return None
    with open(BIN, "rb") as fh:
        fh.seek(seg["start"])
        blob = fh.read(seg["nbytes"])
    cols = {}
    for f in FIELDS:
        boff, cnt = seg["off"][f]
        cols[f] = np.frombuffer(blob, dtype=DT[f], count=cnt, offset=boff - seg["start"])
    n = seg["n"]
    out = []
    for i in range(n):
        bar = {"t": int(cols["t"][i])}
        for f in ("o", "h", "l", "c", "vw"):
            iv = int(cols[f][i])
            bar[f] = None if iv == NULL32 else iv / SC[f]
        vv = int(cols["v"][i])
        bar["v"] = None if vv == NULL64 else vv / SC["v"]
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
