"""THE CANDLE STORE (2026-10-08: a candle's size is only a parameter): the FAST FORM of the candle archive - each pack's settled
candles as exact integer rows, built on this machine from the archive (candles_archive.py), never downloaded: one file per (size, scope)
under paths.DERIVED / "candles" / {size} / s~{scope}.bin. The archive is the record; this is rebuilt from it at will, so its format can
change without a download.

A row is int64 x 8: t (Polygon's epoch-ms), o, h, l, c, vw in millionths of a dollar, v in millionths of a share, n (trades) - every
number Polygon sends, exactly (six decimals); a value past the cell is refused naming it; a missing value is NULL (the cell's minimum).
Rows are in time order; each session's rows come from the archive frame that holds it newest and settled (candles_archive.held).

KEPT CURRENT FROM THE ARCHIVE (refresh, under the file's lock): nothing new in the pack - nothing to do; new frames holding only sessions
after the file's last - their rows appended; a frame holding an earlier session (Polygon corrected it) - the file rebuilt.

File:   b"OCS1" | uint32 header_len | header JSON padded to HEADER bytes | int64 rows [n, 8]
Header: {"size", "scope", "fields", "scales", "null", "rows", "pack_bytes", "frames", "last"}   rows = the rows a reader trusts

  refresh(size, scope)            the file brought up to its pack (returns the header)
  read(size, scope, t0, t1)       the rows with t0 <= t < t1 (epoch-ms) as real-unit columns: t int64; o h l c v vw n float64, NaN = none
  sessions(size, scope)           (first, last) session the file holds, or None

Run: python candle_store.py (rigs on a temporary archive and store)."""
import json
import os
import struct
import threading
from pathlib import Path

import numpy as np

import candles_archive as arc
import exchange_time as XT
import fileio
import paths

MAGIC = b"OCS1"
HEADER = 4096                                     # bytes: the header is rewritten in place (same length) when rows are appended
FIELDS = ["t", "o", "h", "l", "c", "v", "vw", "n"]
SCALES = {"t": 1, "o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "c": 1_000_000, "v": 1_000_000, "vw": 1_000_000, "n": 1}
NULL = -9223372036854775808
LIMIT = 9.2e18
_ROW = 8 * len(FIELDS)
_LOCAL = threading.RLock()


def _root(root):
    return Path(root) if root is not None else paths.DERIVED / "candles"


def path_of(size, scope, root=None):
    return _root(root) / size / arc._name(scope).replace(".pack", ".bin")


def encode(cands, where=""):
    """Polygon's candle dicts (chronological) -> int64 rows [n, 8]. The one place a candle's float becomes a cell: prices and volume
    x 1,000,000 rounded (six decimals kept exactly), the trade count as it is; None -> NULL; a value past the cell is refused."""
    n = len(cands)
    out = np.empty((n, len(FIELDS)), dtype=np.int64)
    for j, f in enumerate(FIELDS):
        if f == "t":
            out[:, j] = np.fromiter((int(c["t"]) for c in cands), dtype=np.int64, count=n)
            continue
        v = np.fromiter(((np.nan if c.get(f) is None else c[f]) for c in cands), dtype=np.float64, count=n)
        s = np.round(v * SCALES[f])
        big = ~np.isnan(s) & (np.abs(s) >= LIMIT)
        if big.any():
            k = int(np.flatnonzero(big)[0])
            raise ValueError("%s: %s %r at t=%s is past the cell" % (where, f, cands[k].get(f), cands[k].get("t")))
        col = np.full(n, NULL, dtype=np.int64)
        ok = ~np.isnan(s)
        col[ok] = s[ok].astype(np.int64)
        out[:, j] = col
    return out


def _head(path):
    with fileio.open_read(path) as fh:
        magic, hl = struct.unpack("<4sI", fh.read(8))
        if magic != MAGIC:
            return None
        h = json.loads(fh.read(hl).decode("utf-8"))
    if h.get("fields") != FIELDS or h.get("scales") != SCALES or h.get("null") != NULL:
        return None                                  # another format: rebuilt, never read with this one's arithmetic
    return h


def _write_head(fh, h):
    b = json.dumps(h, separators=(",", ":")).encode("utf-8")
    if len(b) + 8 > HEADER:
        raise ValueError("a candle store header past %d bytes" % HEADER)
    fh.seek(0)
    fh.write(struct.pack("<4sI", MAGIC, len(b)) + b + b" " * (HEADER - 8 - len(b)))


def _session_of(t_ms):
    return XT.at_ms(t_ms).date().isoformat()


def refresh(size, scope, arch=None, root=None):
    """THE FILE BROUGHT UP TO ITS PACK (see the module's doc). Returns its header (None when the archive holds nothing for the scope)."""
    path = path_of(size, scope, root)
    pack = arc.path_of(size, scope, arch)
    try:
        pb = os.path.getsize(pack)
    except OSError:
        return None
    h = _head(path) if path.exists() else None
    if h is not None and h["pack_bytes"] == pb:
        return h
    with _LOCAL, fileio.FileLock(path.with_suffix(".lock")):
        h = _head(path) if path.exists() else None
        frames = arc.frames(size, scope, arch)
        if h is not None and h["pack_bytes"] == pb:
            return h
        held = arc.held(size, scope, arch)
        if h is not None:
            new = sorted(d for d, i in held.items() if i >= h["frames"])
            if not new:                                      # frames that hold nothing settled yet (asked inside a session): only the stamp moves
                h = dict(h, pack_bytes=pb, frames=len(frames))
                with open(path, "r+b") as fh:
                    _write_head(fh, h)
                return h
            if h["last"] is not None and new[0] > h["last"]:    # only later sessions: appended
                rows = encode(arc.read(size, scope, new[0], new[-1], arch), "%s %s" % (size, scope))
                with open(path, "r+b") as fh:
                    fh.seek(HEADER + h["rows"] * _ROW)
                    fh.write(rows.tobytes())
                    fh.truncate()
                    h = dict(h, rows=h["rows"] + len(rows), pack_bytes=pb, frames=len(frames), last=new[-1])
                    _write_head(fh, h)
                return h
        days = sorted(held)                                  # the whole file, from the archive
        rows = encode(arc.read(size, scope, days[0], days[-1], arch), "%s %s" % (size, scope)) if days else np.empty((0, len(FIELDS)), dtype=np.int64)
        h = {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "pack_bytes": pb,
             "frames": len(frames), "first": days[0] if days else None, "last": days[-1] if days else None}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
        with open(tmp, "wb") as fh:
            _write_head(fh, h)
            fh.write(rows.tobytes())
        fileio.replace(tmp, path)
        return h


def _t_at(fh, k):
    fh.seek(HEADER + k * _ROW)
    return struct.unpack("<q", fh.read(8))[0]


def read(size, scope, t0, t1, arch=None, root=None):
    """The rows with t0 <= t < t1 (epoch-ms) as real-unit columns {t: int64, o h l c v vw n: float64 with NaN for none} - the file
    refreshed from its pack first. Empty columns when it holds none."""
    h = refresh(size, scope, arch, root)
    empty = {f: np.empty(0, dtype=np.int64 if f == "t" else np.float64) for f in FIELDS}
    if h is None or not h["rows"]:
        return empty
    path = path_of(size, scope, root)
    n = h["rows"]
    with fileio.open_read(path) as fh:
        def first_at_or_after(tv):
            lo, hi = 0, n
            while lo < hi:
                mid = (lo + hi) // 2
                if _t_at(fh, mid) < tv:
                    lo = mid + 1
                else:
                    hi = mid
            return lo
        a, b = first_at_or_after(t0), first_at_or_after(t1)
        if b <= a:
            return empty
        fh.seek(HEADER + a * _ROW)
        m = np.frombuffer(fh.read((b - a) * _ROW), dtype=np.int64).reshape(b - a, len(FIELDS))
    out = {"t": m[:, 0].copy()}
    for j, f in enumerate(FIELDS[1:], 1):
        col = m[:, j].astype(np.float64)
        col[m[:, j] == NULL] = np.nan
        out[f] = col / SCALES[f]
    return out


def sessions(size, scope, arch=None, root=None):
    h = refresh(size, scope, arch, root)
    return (h["first"], h["last"]) if h and h["rows"] else None


def _selftest():
    """A temporary archive and store; replies built by hand; the calendar's real sessions."""
    import tempfile
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    td = Path(tempfile.mkdtemp(prefix="orchard-cstore-"))
    A, S = td / "archive", td / "store"
    cal = XT.Calendar.xnys()
    d = [x for x in cal.dates if x >= "2025-03-03"][:6]

    def ms(day, k):                                          # the k-th minute of a session
        return (cal.open(day) + k) * 60000

    def rep(scope, frm, to, cands, asked=None):
        t = (arc.settled_at(to, cal) + 1) * 60 if asked is None else asked
        return {"size": "1minute", "scope": scope, "url": "u", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": cands}).encode()]}

    def bar(day, k, c, v=100.5, vw=None):
        return {"t": ms(day, k), "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": v, "vw": c if vw is None else vw, "n": 4}
    arc.add(rep("R", d[0], d[1], [bar(d[0], 0, 10.0), bar(d[0], 389, 10.25), bar(d[1], 0, 11.0, v=36371.557158, vw=11.000001)]), A)
    got = read("1minute", "R", 0, 2 ** 62, A, S)
    chk("built from the archive: every row, numbers exact (fractional shares, six-decimal VWAPs, the trade count)",
        list(got["c"]) == [10.0, 10.25, 11.0] and got["v"][2] == 36371.557158 and got["vw"][2] == 11.000001 and list(got["n"]) == [4, 4, 4]
        and list(got["t"]) == [ms(d[0], 0), ms(d[0], 389), ms(d[1], 0)])
    chk("a window reads only its rows", list(read("1minute", "R", ms(d[0], 389), ms(d[1], 0), A, S)["c"]) == [10.25])
    h0 = refresh("1minute", "R", A, S)
    arc.add(rep("R", d[2], d[3], [bar(d[2], 5, 12.0), bar(d[3], 7, 13.0)]), A)
    h1 = refresh("1minute", "R", A, S)
    chk("later sessions are appended, the earlier rows untouched", h1["rows"] == 5 and h1["last"] == d[3] and h1["first"] == d[0]
        and list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.0, 12.0, 13.0])
    arc.add(rep("R", d[1], d[1], [bar(d[1], 0, 11.5)]), A)        # Polygon corrects an earlier session
    chk("a correction of an earlier session rebuilds the file: the newest frame's candles read", list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0])
    mid = (cal.open(d[5]) + 30) * 60
    arc.add(rep("R", d[4], d[5], [bar(d[4], 1, 14.0), bar(d[5], 2, 15.0)], asked=mid), A)
    chk("a frame asked inside a session adds the sessions it holds settled, never the one under way",
        list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0])
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.5)]), A)
    chk("...and once it settles, it is appended", list(read("1minute", "R", 0, 2 ** 62, A, S)["c"])[-2:] == [15.0, 15.5])
    arc.add(rep("N", d[0], d[0], [{"t": ms(d[0], 0), "o": None, "h": None, "l": None, "c": 5.0, "v": 0, "vw": None, "n": 0}]), A)
    g = read("1minute", "N", 0, 2 ** 62, A, S)
    chk("a missing value is none (NaN), never zero", np.isnan(g["o"][0]) and np.isnan(g["vw"][0]) and g["c"][0] == 5.0 and g["v"][0] == 0)
    try:
        encode([{"t": 0, "o": 1e13, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}], "rig")
        chk("a value past the cell is refused", False)
    except ValueError:
        chk("a value past the cell is refused", True)
    pth = path_of("1minute", "R", S)
    raw = bytearray(pth.read_bytes())
    raw[:4] = b"OCS0"
    pth.write_bytes(bytes(raw))
    chk("a file of another format is rebuilt, never read", list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.5])
    chk("a scope the archive does not hold reads nothing", len(read("1minute", "NONE", 0, 2 ** 62, A, S)["t"]) == 0 and sessions("1minute", "NONE", A, S) is None)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
