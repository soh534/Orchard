"""THE CANDLE STORE (2026-10-08: a candle's size is only a parameter): the FAST FORM of the candle archive - each pack's settled
candles as exact integer rows, built on this machine from the archive (candles_archive.py), never downloaded: one file per (size, scope)
under paths.DERIVED / "candles" / {size} / s~{scope}.bin. The archive is the record; this is rebuilt from it at will, so its format can
change without a download.

A row is int64 x 8: t (Polygon's epoch-ms), o, h, l, c, vw in millionths of a dollar, v in millionths of a share, n (trades) - every
number Polygon sends, exactly (six decimals); a value past the cell is refused naming it; a missing value is NULL (the cell's minimum).
Rows are in time order; each session's rows come from the archive frame that holds it newest and settled (candles_archive.held).

KEPT CURRENT FROM THE ARCHIVE (refresh, under the file's lock): nothing new in the pack - nothing to do; new frames holding only sessions
after the file's last - their rows appended; a frame holding an earlier session (Polygon corrected it) - the file rebuilt.

THE WHOLE MARKET'S PACK (2026-10-08: days are stored the way minutes are): where the archive has a whole-market pack for a size
(the 1-day candles of every security, a session a reply), it is the source of every security's file of that size - refresh_market
writes each session the pack holds into the files of the securities that traded in it (a later session appended, a corrected one put in
place of the old rows), its own state in {size}/@market.json (the pack as far as it was taken in, and the frame holding each session).
So a security's days and its minutes are the same kind of file, read the same way.

File:   b"OCS1" | uint32 header_len | header JSON padded to HEADER bytes | int64 rows [n, 8]
Header: {"size", "scope", "fields", "scales", "null", "rows", "pack_bytes", "frames", "last"}   rows = the rows a reader trusts

  refresh(size, scope)            the file brought up to its pack (returns the header)
  read(size, scope, t0, t1)       the rows with t0 <= t < t1 (epoch-ms) as real-unit columns: t int64; o h l c v vw n float64, NaN = none
  sessions(size, scope)           (first, last) session the file holds, or None
  refresh_market(size)            every security's file of `size` brought up to the whole-market pack (returns its state)
  scopes(size)                    the securities with a file of `size`

Run: python candle_store.py (rigs on a temporary archive and store)."""
import json
import os
import struct
import threading
import time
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
    return _root(root) / size / (arc.stem(scope) + ".bin")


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
    """THE FILE BROUGHT UP TO ITS PACK (see the module's doc). Returns its header (None when the archive holds nothing for the scope).
    A size the archive keeps for the whole market: that pack is the source (refresh_market), the security's file read from there."""
    path = path_of(size, scope, root)
    if size in arc.WHOLE_MARKET:
        refresh_market(size, arch, root)
        if path.exists() and _head(path) is None:            # a file of another format: this security's file written again from the whole pack
            _rebuild_one(size, scope, arch, root)
        return _head(path) if path.exists() else None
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
            changed = sorted(d for d, i in held.items() if i >= h["frames"])
            if changed:                                      # new sessions or corrected ones: their rows put in place (_put)
                got = arc.read(size, scope, changed[0], changed[-1], arch)
                cset = set(changed)
                rows = encode([c for c in got if XT.at_ms(c["t"]).date().isoformat() in cset], "%s %s" % (size, scope))
                _put(size, scope, changed, rows, root)
                h = _head(path)
            h = dict(h, pack_bytes=pb, frames=len(frames))
            with open(path, "r+b") as fh:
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


def arc_market():
    import polygon_fetch as pf
    return pf.MARKET


_DAY_STARTS = []


def _sessions_of(t):
    """The session (ISO date) of each epoch-ms in `t`: the exchange day it falls in."""
    cal = XT.Calendar.xnys()
    if len(_DAY_STARTS) != len(cal.dates):
        _DAY_STARTS[:] = [XT.et(d, "00:00") * 60000 for d in cal.dates]
    k = np.searchsorted(np.asarray(_DAY_STARTS, dtype=np.int64), np.asarray(t, dtype=np.int64), side="right") - 1
    return [cal.dates[int(i)] for i in k]


def day_index(t):
    """The calendar index (XT.Calendar.xnys().dates) of the exchange day each epoch-ms in `t` falls in - numpy, for many rows at once."""
    cal = XT.Calendar.xnys()
    if len(_DAY_STARTS) != len(cal.dates):
        _DAY_STARTS[:] = [XT.et(d, "00:00") * 60000 for d in cal.dates]
    return np.searchsorted(np.asarray(_DAY_STARTS, dtype=np.int64), np.asarray(t, dtype=np.int64), side="right") - 1


def read_ints(size, scope, root=None):
    """A security's whole file as its exact int64 rows [n, 8] (FIELDS) - no refresh, no units: for a reader that copies cells (the dataset)."""
    path = path_of(size, scope, root)
    h = _head(path)
    if h is None:
        raise ValueError("%s %s: no candle store file of this format" % (size, scope))
    with fileio.open_read(path) as fh:
        fh.seek(HEADER)
        return np.frombuffer(fh.read(h["rows"] * _ROW), dtype=np.int64).reshape(h["rows"], len(FIELDS))


def _put(size, scope, days, rows, root):
    """A security's rows of the sessions `days` (sorted) replaced by `rows` (encode()d, in time order): appended when every one of `days`
    is after the file's last session; written in place of the old when the old block has as many rows; else the file rewritten."""
    path = path_of(size, scope, root)
    h = _head(path) if path.exists() else None
    if h is None:
        hh = {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "source": arc_market(),
              "first": _sessions_of(rows[:1, 0])[0] if len(rows) else None, "last": _sessions_of(rows[-1:, 0])[0] if len(rows) else None}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
        with open(tmp, "wb") as fh:
            _write_head(fh, hh)
            fh.write(rows.tobytes())
        fileio.replace(tmp, path)
        return
    if h["last"] is None or days[0] > h["last"]:
        if not len(rows):
            return
        with open(path, "r+b") as fh:
            fh.seek(HEADER + h["rows"] * _ROW)
            fh.write(rows.tobytes())
            fh.truncate()
            _write_head(fh, dict(h, rows=h["rows"] + len(rows), first=h["first"] or _sessions_of(rows[:1, 0])[0], last=_sessions_of(rows[-1:, 0])[0]))
        return
    n = h["rows"]
    t0 = XT.et(days[0], "00:00") * 60000
    with fileio.open_read(path) as fh:
        lo, hi = 0, n                                        # the first row of the earliest session being put
        while lo < hi:
            mid = (lo + hi) // 2
            if _t_at(fh, mid) < t0:
                lo = mid + 1
            else:
                hi = mid
        fh.seek(HEADER + lo * _ROW)
        tail = np.frombuffer(fh.read((n - lo) * _ROW), dtype=np.int64).reshape(n - lo, len(FIELDS))
    if not len(tail) or set(_sessions_of(tail[:, 0])) <= set(days):    # the sessions put are the file's last: cut there, append
        if np.array_equal(tail, rows):
            return
        with open(path, "r+b") as fh:
            fh.seek(HEADER + lo * _ROW)
            fh.write(rows.tobytes())
            fh.truncate()
            nn = lo + len(rows)
            last = _sessions_of(rows[-1:, 0])[0] if len(rows) else (_sessions_of([_t_at(fh, nn - 1)])[0] if nn else None)
            _write_head(fh, dict(h, rows=nn, last=last, first=h["first"] if lo else (_sessions_of(rows[:1, 0])[0] if len(rows) else None)))
        return
    with fileio.open_read(path) as fh:
        fh.seek(HEADER)
        cur = np.frombuffer(fh.read(h["rows"] * _ROW), dtype=np.int64).reshape(h["rows"], len(FIELDS))
    sess = np.array(_sessions_of(cur[:, 0]))
    inside = np.isin(sess, days)
    k = np.flatnonzero(inside)
    if len(k) == len(rows) and len(k) and k[-1] - k[0] + 1 == len(k):
        if np.array_equal(cur[k], rows):
            return
        with open(path, "r+b") as fh:
            fh.seek(HEADER + int(k[0]) * _ROW)
            fh.write(rows.tobytes())
        return
    new = np.concatenate([cur[~inside], rows]) if len(rows) else cur[~inside]
    new = new[np.argsort(new[:, 0], kind="stable")]
    hh = dict(h, rows=int(len(new)), first=_sessions_of(new[:1, 0])[0] if len(new) else None, last=_sessions_of(new[-1:, 0])[0] if len(new) else None)
    tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    with open(tmp, "wb") as fh:
        _write_head(fh, hh)
        fh.write(new.tobytes())
    fileio.replace(tmp, path)


_MSTATE = {}                                      # str(state path) -> (its mtime, the state)
MARKET_CHUNK = 200                                # sessions taken in at once (their candles held as integer rows, not dicts)


def _mstate_path(size, root):
    return _root(root) / size / "@market.json"


def refresh_market(size, arch=None, root=None, progress=None):
    """EVERY SECURITY'S FILE OF `size` BROUGHT UP TO THE WHOLE-MARKET PACK (see the module's doc): the sessions whose holding frame moved
    since the state (newly held, or corrected) are written into the files of the securities that traded in them - and of those that did
    before a correction and no longer do (their old rows removed). Returns the state {pack_bytes, frames, held, changed_at, tickers}."""
    mk = arc_market()
    pack = arc.path_of(size, mk, arch)
    try:
        pb = os.path.getsize(pack)
    except OSError:
        return None
    sp = _mstate_path(size, root)
    st = _read_state(sp)
    if st["pack_bytes"] == pb:
        return st
    with _LOCAL, fileio.FileLock(sp.with_suffix(".lock")):
        st = _read_state(sp)
        if st["pack_bytes"] == pb:
            return st
        held = arc.held(size, mk, arch)
        fr = arc.frames(size, mk, arch)
        changed = sorted(d for d, i in held.items() if st["held"].get(d) != i)
        tickers = set(st["tickers"])
        for c0 in range(0, len(changed), MARKET_CHUNK):
            chunk = changed[c0:c0 + MARKET_CHUNK]
            tk_all, rows_all, old_tk = [], [], set()
            for d in chunk:
                cands = arc._by_session(arc._results(arc.pages(size, mk, fr[held[d]], arch)), fr[held[d]][0], {d}).get(d, [])
                tk_all += [c["T"] for c in cands]
                rows_all.append(encode(cands, "%s %s %s" % (size, mk, d)))
                j = st["held"].get(d)
                if j is not None and j < len(fr):                    # a correction: who traded in the session before (their old rows go if they no longer do)
                    old_tk.update(c["T"] for c in arc._by_session(arc._results(arc.pages(size, mk, fr[j], arch)), fr[j][0], {d}).get(d, []))
            rows = np.concatenate(rows_all) if rows_all else np.empty((0, len(FIELDS)), dtype=np.int64)
            tk = np.array(tk_all, dtype=object)
            order = np.lexsort((rows[:, 0], tk)) if len(tk) else np.empty(0, dtype=np.int64)
            tk, rows = tk[order], rows[order]
            cuts = np.flatnonzero(np.r_[True, tk[1:] != tk[:-1]]) if len(tk) else np.empty(0, dtype=np.int64)
            ends = np.r_[cuts[1:], len(tk)]
            seen = set()
            for a, b in zip(cuts.tolist(), ends.tolist()):
                t = tk[a]
                seen.add(t)
                _put(size, t, chunk, rows[a:b], root)
            for t in old_tk - seen:
                _put(size, t, chunk, np.empty((0, len(FIELDS)), dtype=np.int64), root)
            tickers |= seen
            if progress is not None:
                progress(min(c0 + MARKET_CHUNK, len(changed)), len(changed))
        st = {"pack_bytes": pb, "frames": len(fr), "held": held, "changed_at": time.time() if changed else st.get("changed_at"), "tickers": sorted(tickers)}
        sp.parent.mkdir(parents=True, exist_ok=True)
        fileio.write_json(sp, st)
        _MSTATE[str(sp)] = (os.path.getmtime(sp), st)
        return st


def _rebuild_one(size, scope, arch=None, root=None):
    """One security's file of a whole-market size written again from every session the pack holds (a file of another format)."""
    mk = arc_market()
    with _LOCAL, fileio.FileLock(_mstate_path(size, root).with_suffix(".lock")):
        held = arc.held(size, mk, arch)
        fr = arc.frames(size, mk, arch)
        cands = []
        for d in sorted(held):
            cands += [c for c in arc._by_session(arc._results(arc.pages(size, mk, fr[held[d]], arch)), fr[held[d]][0], {d}).get(d, []) if c.get("T") == scope]
        path = path_of(size, scope, root)
        path.unlink()
        _put(size, scope, sorted(held)[:1] or ["0000-00-00"], encode(cands, "%s %s" % (size, scope)), root)


def _read_state(sp):
    try:
        mt = os.path.getmtime(sp)
    except OSError:
        return {"pack_bytes": 0, "frames": 0, "held": {}, "changed_at": None, "tickers": []}
    hit = _MSTATE.get(str(sp))
    if hit and hit[0] == mt:
        return hit[1]
    st = fileio.read_json(sp)
    _MSTATE[str(sp)] = (mt, st)
    return st


def market_state(size, root=None):
    """The whole-market pack's state as last taken in (no refresh): {pack_bytes, frames, held, changed_at, tickers}."""
    return _read_state(_mstate_path(size, root))


def scopes(size, root=None):
    """The securities with a file of `size`."""
    d = _root(root) / size
    return sorted(arc.scope_of(p.name[:-4]) for p in d.glob("s~*.bin")) if d.exists() else []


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
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.75), bar(d[5], 380, 16.0)]), A)   # the last session asked again: an after-hours candle more, a price revised
    chk("a correction of the file's last session: its rows replaced at the tail, every earlier row untouched", list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.75, 16.0]
        and sessions("1minute", "R", A, S) == (d[0], d[5]))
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
    chk("a file of another format is rebuilt, never read", list(read("1minute", "R", 0, 2 ** 62, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.75, 16.0])
    chk("a scope the archive does not hold reads nothing", len(read("1minute", "NONE", 0, 2 ** 62, A, S)["t"]) == 0 and sessions("1minute", "NONE", A, S) is None)
    # THE WHOLE MARKET'S PACK: three sessions of two securities (B absent on the second) - each security's file holds its own days; a
    # later session appended; a corrected session put in place (same rows), one that drops a security removes its row; a pack unchanged
    # writes nothing
    M = td / "marchive"
    MS = td / "mstore"

    def mrep(day, bars, asked=None):
        t = (arc.settled_at(day, cal) + 1) * 60 if asked is None else asked
        return {"size": "1day", "scope": "@market", "url": "g", "asked": {"from": day, "to": day}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": bars}).encode()]}

    def dbar(T, day, c):
        return {"T": T, "t": cal.close(day) * 60000, "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1000.25, "vw": c, "n": 9}
    for k, day in enumerate(d[:3]):
        arc.add(mrep(day, [dbar("A", day, 10.0 + k)] + ([] if k == 1 else [dbar("BBw", day, 20.0 + k)])), M)
    st = refresh_market("1day", M, MS)
    ga = read("1day", "A", 0, 2 ** 62, M, MS)
    gb = read("1day", "BBw", 0, 2 ** 62, M, MS)
    chk("the whole market's days into each security's file: A three days, BBw the two it traded (case kept)", list(ga["c"]) == [10.0, 11.0, 12.0]
        and list(gb["c"]) == [20.0, 22.0] and scopes("1day", MS) == ["A", "BBw"] and sorted(st["held"]) == d[:3])
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)
    refresh_market("1day", M, MS)
    chk("a later session appended", list(read("1day", "A", 0, 2 ** 62, M, MS)["c"]) == [10.0, 11.0, 12.0, 13.0] and list(read("1day", "BBw", 0, 2 ** 62, M, MS)["c"]) == [20.0, 22.0, 23.0])
    arc.add(mrep(d[1], [dbar("A", d[1], 11.5)]), M)                     # a correction, same rows: A's second day in place
    arc.add(mrep(d[2], [dbar("A", d[2], 12.0)]), M)                     # a correction that drops BBw from the third day
    refresh_market("1day", M, MS)
    chk("a corrected session put in place; one that drops a security removes its row", list(read("1day", "A", 0, 2 ** 62, M, MS)["c"]) == [10.0, 11.5, 12.0, 13.0]
        and list(read("1day", "BBw", 0, 2 ** 62, M, MS)["c"]) == [20.0, 23.0])
    mt0 = os.path.getmtime(path_of("1day", "A", MS))
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)   # asked again, the same: a confirmation
    refresh_market("1day", M, MS)
    chk("asked again with the same answer: nothing rewritten", os.path.getmtime(path_of("1day", "A", MS)) == mt0)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
