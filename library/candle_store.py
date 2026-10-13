"""THE CANDLE STORE (2026-10-08: a candle's size is only a parameter; 2026-10-11, ONE FORMAT AT EVERY SIZE): the prepared form
of the candle archive - each pack's settled candles as exact integer rows that mean the same thing at every size, built on this machine
from the archive (candles_archive.py) and nothing else, never downloaded: one file per (size, scope) under paths.DERIVED / "store" /
{size} / s~{scope}.bin, the size a size value (1m, 1D - exchange_time.size_named of the archive's Polygon size). The archive is the
record; this is rebuilt from it at will.

A row is int64 x 9: start and end (nanoseconds since the epoch: the stretch of time the candle covers, THE ONE CUT applied to Polygon's
stamp and the record's size - a 1-minute candle its minute, a 1-day candle its trading day 04:00-20:00), o, h, l, c, vw in millionths of a
dollar, v in millionths of a share, n (trades) - every number Polygon sends, exactly; a value past the cell is refused naming it; a
missing value is NULL (the cell's minimum); a candle stamped outside every trading day is refused naming it. Rows are in time order; each
session's rows come from the archive frame that holds it newest and settled (candles_archive.held). THIS IS THE ONE PLACE THAT KNOWS
POLYGON'S REPLIES: its size names, its stamps, its whole-market replies.

KEPT CURRENT FROM THE ARCHIVE (refresh, under the file's lock): nothing new in the pack - nothing to do; new frames holding only sessions
after the file's last - their rows appended; a frame holding an earlier session (Polygon corrected it) - its rows put in place.

THE WHOLE MARKET'S PACK: where the archive holds a whole-market pack for a size (a session's candles of every security in one reply), it
is the source of every security's file of that size - refresh_market writes each session the pack holds into the files of the securities
that traded in it (a later session appended, a corrected one put in place, a security dropped from a session removed), its own state in
{size}/@market.json. So every security's candles of every size are the same kind of file, read the same way.

File:   b"OCS2" | uint32 header_len | header JSON padded to HEADER bytes | int64 rows [n, 9]
Header: {"size", "scope", "fields", "scales", "null", "rows", "pack_bytes", "frames", "first", "last"}   rows = the rows a reader trusts

  refresh(size, scope)            the file brought up to its pack (returns the header)
  read(size, scope, t0, t1)       the rows starting in [t0, t1) (nanoseconds) as real-unit columns: start, end int64; o h l c v vw n
                                  float64, NaN = none
  read_ints(size, scope)          the whole file's int64 rows (the dataset build copies cells)
  sessions(size, scope)           (first, last) session the file holds, or None
  refresh_market(size)            every security's file of `size` brought up to the whole-market pack (returns its state)
  asked(size, scope)              when each session's data was last seen: the moment the archive last asked it, by trading day
  fix_seq() / fixes_since(seq)    THE FIX LOG: every rewrite of a session the store already held before a newer one (a correction, a
                                  history filled in late) - what a kept run asks to know whether the data it read is still the data
  scopes(size) / sizes()          the securities with a file of `size` / the sizes the archive holds

Run: python candle_store.py (rigs on a temporary archive and store)."""
import json
import os
import struct
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

import candles_archive as arc
import exchange_time as XT
import fileio
import paths
import polygon_fetch as pf

MAGIC = b"OCS2"
HEADER = 4096                                     # bytes: the header is rewritten in place (same length) when rows are appended
FIELDS = ["start", "end", "o", "h", "l", "c", "v", "vw", "n"]
SCALES = {"start": 1, "end": 1, "o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "c": 1_000_000, "v": 1_000_000, "vw": 1_000_000, "n": 1}
NULL = -9223372036854775808
LIMIT = 9.2e18
_ROW = 8 * len(FIELDS)
_LOCAL = threading.RLock()
_MS = 1_000_000                                   # nanoseconds in a millisecond: Polygon stamps in milliseconds


def _root(root):
    return Path(root) if root is not None else paths.DERIVED / "store"


def path_of(size, scope, root=None):
    return _root(root) / size / (arc.stem(scope) + ".bin")


def archive_size(size):
    """The archive's (Polygon's) name for the candles of a size value."""
    want = XT.named(size)
    hit = next((k for k, v in pf.SIZES.items() if tuple(v) == want), None)
    if hit is None:
        raise ValueError("Polygon publishes no record of size %s" % size)
    return hit


def sizes(arch=None):
    """The size values the archive holds packs of (Polygon's records, named as sizes)."""
    root = Path(arch) if arch is not None else paths.ARCHIVE
    out = []
    for k, v in pf.SIZES.items():
        if (root / k).exists():
            out.append(XT.size_named(*v))
    return sorted(out)


_MARKET = {}                                      # (size, archive) -> (whether a whole-market pack is there, when looked): a pack, once there, stays (append-only)
_MARKET_LOOK = 60.0                               # s between looks for a pack not there yet (a machine's first sync writes it)


def market(size, arch=None):
    """Whether the archive keeps this size's candles as whole-market replies (the pack a security's file is taken from)."""
    key = (size, str(arch if arch is not None else paths.ARCHIVE))
    hit = _MARKET.get(key)
    if hit is not None and (hit[0] or time.time() - hit[1] < _MARKET_LOOK):
        return hit[0]
    there = arc.path_of(archive_size(size), pf.MARKET, arch).exists()
    _MARKET[key] = (there, time.time())
    return there


def encode(cands, size, where="", cal=None):
    """Polygon's candle dicts (chronological) of a record of `size` -> int64 rows [n, 9]. The one place a stamp becomes a stretch of
    time (the one cut: the candle of `size` holding Polygon's stamp) and a float a cell: prices and volume x 1,000,000 rounded (six
    decimals kept exactly), the trade count as it is; None -> NULL; a value past the cell, or a stamp in no trading day, is refused."""
    cal = cal or XT.Calendar.xnys()
    n = len(cands)
    out = np.empty((n, len(FIELDS)), dtype=np.int64)
    t = np.fromiter((int(c["t"]) for c in cands), dtype=np.int64, count=n) * _MS
    s, e = XT.span_many(cal, t, size)
    if n and (s < 0).any():
        k = int(np.flatnonzero(s < 0)[0])
        raise ValueError("%s: a candle stamped %s lies in no trading day" % (where, XT.wall(int(t[k]), True)))
    out[:, 0], out[:, 1] = s, e
    for j, f in enumerate(FIELDS[2:], 2):
        v = np.fromiter(((np.nan if c.get(f) is None else c[f]) for c in cands), dtype=np.float64, count=n)
        sc = np.round(v * SCALES[f])
        big = ~np.isnan(sc) & (np.abs(sc) >= LIMIT)
        if big.any():
            k = int(np.flatnonzero(big)[0])
            raise ValueError("%s: %s %r at t=%s is past the cell" % (where, f, cands[k].get(f), cands[k].get("t")))
        col = np.full(n, NULL, dtype=np.int64)
        ok = ~np.isnan(sc)
        col[ok] = sc[ok].astype(np.int64)
        out[:, j] = col
    return out


_HEADS = OrderedDict()                            # str(path) -> ((mtime, size), header): a file's header kept while the file is unchanged


def _head(path):
    st = fileio.stat(path)
    key = (st.st_mtime_ns, st.st_size)
    hit = _HEADS.get(str(path))
    if hit is not None and hit[0] == key:
        _HEADS.move_to_end(str(path))
        return hit[1]
    with fileio.open_read(path) as fh:
        magic, hl = struct.unpack("<4sI", fh.read(8))
        if magic != MAGIC:
            return None
        h = json.loads(fh.read(hl).decode("utf-8"))
    if h.get("fields") != FIELDS or h.get("scales") != SCALES or h.get("null") != NULL:
        return None                                  # another format: rebuilt, never read with this one's arithmetic
    _HEADS[str(path)] = (key, h)
    while len(_HEADS) > 4096:
        _HEADS.popitem(last=False)
    return h


def _write_head(fh, h):
    b = json.dumps(h, separators=(",", ":")).encode("utf-8")
    if len(b) + 8 > HEADER:
        raise ValueError("a candle store header past %d bytes" % HEADER)
    fh.seek(0)
    fh.write(struct.pack("<4sI", MAGIC, len(b)) + b + b" " * (HEADER - 8 - len(b)))


def _sessions_of(start):
    """The session (ISO date) of each row's start (nanoseconds)."""
    cal = XT.Calendar.xnys()
    return [cal.dates[int(k)] for k in XT.days_of(cal, start)]


def _polygon_session(c):
    return XT.at_ms(c["t"]).date().isoformat()


def refresh(size, scope, arch=None, root=None):
    """THE FILE BROUGHT UP TO ITS PACK (see the module's doc). Returns its header (None when the archive holds nothing for the scope).
    A size the archive keeps as whole-market replies: that pack is the source (refresh_market), the security's file read from there."""
    path = path_of(size, scope, root)
    if market(size, arch):
        refresh_market(size, arch, root)
        if path.exists() and _head(path) is None:            # a file of another format: this security's file written again from the whole pack
            _rebuild_one(size, scope, arch, root)
        return _head(path) if path.exists() else None
    asz = archive_size(size)
    pack = arc.path_of(asz, scope, arch)
    try:
        pb = os.path.getsize(pack)
    except OSError:
        return None
    h = _head(path) if path.exists() else None
    if h is not None and h["pack_bytes"] == pb:
        return h
    with _LOCAL, fileio.FileLock(path.with_suffix(".lock")):
        h = _head(path) if path.exists() else None
        frames = arc.frames(asz, scope, arch)
        if h is not None and h["pack_bytes"] == pb:
            return h
        held = arc.held(asz, scope, arch)
        if h is not None:
            changed = sorted(d for d, i in held.items() if i >= h["frames"])
            fixed = [d for d in changed if h["last"] is not None and d <= h["last"] and d != h.get("tail")]   # the tail session settling is no fix: nothing of it was settled before
            if fixed:                                        # a session the file held, or one before its last, put again: logged before it is written
                log_fix(size, scope, fixed[0], root)
            if changed:                                      # new sessions or corrected ones: their rows put in place (_put)
                got = arc.read(asz, scope, changed[0], changed[-1], arch)
                cset = set(changed)
                rows = encode([c for c in got if _polygon_session(c) in cset], size, "%s %s" % (size, scope))
                _put(size, scope, changed, rows, root)
                h = _settled(_head(path), changed)                 # the tail session among them has settled: it is no tail now
            h = dict(h, pack_bytes=pb, frames=len(frames))
            with open(path, "r+b") as fh:
                _write_head(fh, h)
            return h
        days = sorted(held)                                  # the whole file, from the archive
        rows = encode(arc.read(asz, scope, days[0], days[-1], arch), size, "%s %s" % (size, scope)) if days else np.empty((0, len(FIELDS)), dtype=np.int64)
        h = {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "pack_bytes": pb,
             "frames": len(frames), "first": days[0] if days else None, "last": days[-1] if days else None}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
        with open(tmp, "wb") as fh:
            _write_head(fh, h)
            fh.write(rows.tobytes())
        fileio.replace(tmp, path)
        return h


def read_ints(size, scope, root=None):
    """A security's whole file as its exact int64 rows [n, 9] (FIELDS) - no refresh, no units: for a reader that copies cells (the dataset)."""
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
        hh = {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "source": pf.MARKET,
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
    t0 = XT.parts_ns(XT.Calendar.xnys(), days[0])[0]
    with fileio.open_read(path) as fh:
        lo, hi = 0, n                                        # the first row of the earliest session being put
        while lo < hi:
            mid = (lo + hi) // 2
            if _start_at(fh, mid) < t0:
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
            last = _sessions_of(rows[-1:, 0])[0] if len(rows) else (_sessions_of([_start_at(fh, nn - 1)])[0] if nn else None)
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


def _settled(h, sessions):
    """A header whose tail session is among `sessions` just put from the archive: the tail is no tail."""
    if h is not None and h.get("tail") in set(sessions):
        return {k: v for k, v in h.items() if k not in ("tail", "tail_reach", "tail_asked")}
    return h


def tail(size, scope, session, since, rows, reach, asked_at, root=None, arch=None):
    """THE SESSION UNDER WAY AS THE FILE'S TAIL (2026-10-13: the feed's reply received and added to the one format, read by the
    lowest level - no second holder of candles): `rows` (encode()d; the candles of the trading day under way so far, none when nothing
    has traded) written in place of whatever the file holds from `since` (that trading day's start, nanoseconds) on - the previous reply's
    tail, or nothing - in one open; replaced by the next reply and finally by the settled rows from the archive (refresh clears the tail
    then); the header says the session, how far the reply reaches (`tail_reach`) and when it was asked (`tail_asked`). Not a fix of a
    session held: nothing of it was settled."""
    refresh(size, scope, arch, root)                                   # the file brought up to its pack first (a name read for the first time has no file yet)
    path = path_of(size, scope, root)
    since = int(since)
    with _LOCAL, fileio.FileLock(path.with_suffix(".lock")):
        h = _head(path) if path.exists() else None
        if h is None:
            hh = {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "pack_bytes": 0, "frames": 0,
                  "first": session if len(rows) else None, "last": session if len(rows) else None, "tail": session, "tail_reach": int(reach), "tail_asked": int(asked_at)}
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
            with open(tmp, "wb") as fh:
                _write_head(fh, hh)
                fh.write(rows.tobytes())
            fileio.replace(tmp, path)
            return
        n = h["rows"]
        with open(path, "r+b") as fh:
            lo, hi = 0, n                                              # the first row starting at or after the trading day's start: from there on the file holds only that day
            while lo < hi:
                mid = (lo + hi) // 2
                if _start_at(fh, mid) < since:
                    lo = mid + 1
                else:
                    hi = mid
            fh.seek(HEADER + lo * _ROW)
            fh.write(rows.tobytes())
            fh.truncate()
            nn = lo + len(rows)
            last = session if len(rows) else (_sessions_of([_start_at(fh, lo - 1)])[0] if lo else None)
            _write_head(fh, dict(h, rows=nn, first=h["first"] or (session if len(rows) else None), last=last, tail=session, tail_reach=int(reach), tail_asked=int(asked_at)))


def tail_of(size, scope, root=None):
    """The file's tail session - (session, reach, asked_at) - or None when it holds none."""
    path = path_of(size, scope, root)
    h = _head(path) if path.exists() else None
    if h is None or h.get("tail") is None:
        return None
    return h["tail"], int(h["tail_reach"]), int(h["tail_asked"])


_MSTATE = {}                                      # str(state path) -> (its mtime, the state)
MARKET_CHUNK = 200                                # sessions taken in at once (their candles held as integer rows, not dicts)


def _mstate_path(size, root):
    return _root(root) / size / "@market.json"


def refresh_market(size, arch=None, root=None, progress=None):
    """EVERY SECURITY'S FILE OF `size` BROUGHT UP TO THE WHOLE-MARKET PACK (see the module's doc): the sessions whose holding frame moved
    since the state (newly held, or corrected) are written into the files of the securities that traded in them - and of those that did
    before a correction and no longer do (their old rows removed). Returns the state {pack_bytes, frames, held, changed_at, tickers}."""
    mk, asz = pf.MARKET, archive_size(size)
    pack = arc.path_of(asz, mk, arch)
    try:
        pb = os.path.getsize(pack)
    except OSError:
        return None
    sp = _mstate_path(size, root)
    st = _read_state(sp)
    if st["pack_bytes"] == pb:
        return st
    cal = XT.Calendar.xnys()
    with _LOCAL, fileio.FileLock(sp.with_suffix(".lock")):
        st = _read_state(sp)
        if st["pack_bytes"] == pb:
            return st
        held = arc.held(asz, mk, arch)
        fr = arc.frames(asz, mk, arch)
        changed = sorted(d for d, i in held.items() if st["held"].get(d) != i)
        newest = max(st["held"]) if st["held"] else None
        fixed = [d for d in changed if newest is not None and d <= newest]
        if fixed:                                            # a session held before, or one before the newest held, put again: logged before it is written
            log_fix(size, mk, fixed[0], root)
        tickers = set(st["tickers"])
        for c0 in range(0, len(changed), MARKET_CHUNK):
            chunk = changed[c0:c0 + MARKET_CHUNK]
            tk_all, rows_all, old_tk = [], [], set()
            for d in chunk:
                cands = arc._by_session(arc._results(arc.pages(asz, mk, fr[held[d]], arch)), fr[held[d]][0], {d}).get(d, [])
                tk_all += [c["T"] for c in cands]
                rows_all.append(encode(cands, size, "%s %s %s" % (size, mk, d), cal))
                j = st["held"].get(d)
                if j is not None and j < len(fr):                    # a correction: who traded in the session before (their old rows go if they no longer do)
                    old_tk.update(c["T"] for c in arc._by_session(arc._results(arc.pages(asz, mk, fr[j], arch)), fr[j][0], {d}).get(d, []))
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
                hh = _head(path_of(size, t, root))
                if hh is not None and hh.get("tail") in chunk:          # the tail session among them has settled: it is no tail now
                    with open(path_of(size, t, root), "r+b") as fh:
                        _write_head(fh, _settled(hh, chunk))
            for t in old_tk - seen:
                _put(size, t, chunk, np.empty((0, len(FIELDS)), dtype=np.int64), root)
            tickers |= seen
            if progress is not None:
                progress(min(c0 + MARKET_CHUNK, len(changed)), len(changed))
        st = {"pack_bytes": pb, "frames": len(fr), "held": held, "asked": arc.asked(asz, mk, arch), "changed_at": time.time() if changed else st.get("changed_at"),
              "tickers": sorted(tickers)}
        sp.parent.mkdir(parents=True, exist_ok=True)
        fileio.write_json(sp, st)
        _MSTATE[str(sp)] = (os.path.getmtime(sp), st)
        return st


def _rebuild_one(size, scope, arch=None, root=None):
    """One security's file of a whole-market size written again from every session the pack holds (a file of another format)."""
    mk, asz = pf.MARKET, archive_size(size)
    with _LOCAL, fileio.FileLock(_mstate_path(size, root).with_suffix(".lock")):
        held = arc.held(asz, mk, arch)
        fr = arc.frames(asz, mk, arch)
        cands = []
        for d in sorted(held):
            cands += [c for c in arc._by_session(arc._results(arc.pages(asz, mk, fr[held[d]], arch)), fr[held[d]][0], {d}).get(d, []) if c.get("T") == scope]
        path = path_of(size, scope, root)
        path.unlink()
        _put(size, scope, sorted(held)[:1] or ["0000-00-00"], encode(cands, size, "%s %s" % (size, scope)), root)


def _read_state(sp):
    try:
        mt = os.path.getmtime(sp)
    except OSError:
        return {"pack_bytes": 0, "frames": 0, "held": {}, "asked": {}, "changed_at": None, "tickers": []}
    hit = _MSTATE.get(str(sp))
    if hit and hit[0] == mt:
        return hit[1]
    st = fileio.read_json(sp)
    if "asked" not in st:                            # a state of the earlier format (no moments): taken in again - its sessions unchanged, the moments added
        st = dict(st, pack_bytes=0, asked={})
    _MSTATE[str(sp)] = (mt, st)
    return st


def market_state(size, root=None):
    """The whole-market pack's state as last taken in (no refresh): {pack_bytes, frames, held, asked, changed_at, tickers}."""
    return _read_state(_mstate_path(size, root))


def _fix_path(root=None):
    return _root(root) / "fixes.jsonl"


_FIX_SEQ = {}                                     # str(log path) -> (its size in bytes, its entries)


def _fixes(root=None):
    """The fix log's entries, in order: [{seq, size, scope, first, at}] - kept while the file's size is unchanged (it only grows)."""
    p = _fix_path(root)
    try:
        n = os.path.getsize(p)
    except OSError:
        return []
    hit = _FIX_SEQ.get(str(p))
    if hit is not None and hit[0] == n:
        return hit[1]
    out = [json.loads(line) for line in fileio.read_text(p).splitlines() if line.strip()]
    _FIX_SEQ[str(p)] = (n, out)
    return out


def log_fix(size, scope, first, root=None):
    """A REWRITE OF DATA ALREADY HELD (2026-10-11): `scope`'s file of `size` is about to take the sessions from `first` again (a correction,
    or a session before its last one arriving late) - appended to the fix log before the rows are written, so a reader that saw the old
    rows always finds the entry (a kept run then starts over, or from before `first`)."""
    p = _fix_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(p.with_suffix(".lock")):
        seq = len(_fixes(root)) + 1
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"seq": seq, "size": size, "scope": scope, "first": first, "at": time.time()}) + "\n")


def fix_seq(root=None):
    """How many fixes the log holds: a reader notes it before it reads, and later asks what came after."""
    return len(_fixes(root))


def fixes_since(seq, root=None):
    """The fixes logged after the `seq`-th."""
    return _fixes(root)[seq:]


NEVER = -1                                        # a session never asked
_ASKED = OrderedDict()                            # (size, the file the moments come from) -> (its bytes, the moments by trading day)
_ASKED_MAX = 512


def asked(size, scope, arch=None, root=None):
    """WHEN EACH SESSION'S DATA WAS SEEN (2026-10-11): the moment (nanoseconds) the archive last asked each session of `scope` and held it
    settled - by a frame or a confirmation (candles_archive.asked) - as an array by the calendar's trading days, NEVER for one never asked.
    The data of a session reaches no further than that moment less the feed's delay (candles.StoreRecord.reach). A size kept as
    whole-market replies: the pack's moments, as refresh_market took them in."""
    cal = XT.Calendar.xnys()
    if market(size, arch):
        st = refresh_market(size, arch, root) or _read_state(_mstate_path(size, root))
        key, ck, got = st["pack_bytes"], (size, str(_mstate_path(size, root))), (lambda: st["asked"])
    else:
        asz = archive_size(size)
        pack = arc.path_of(asz, scope, arch)
        try:
            key = os.path.getsize(pack)
        except OSError:
            key = None
        ck, got = (size, str(pack)), (lambda: arc.asked(asz, scope, arch))
    hit = _ASKED.get(ck)
    if hit is not None and hit[0] == key:
        _ASKED.move_to_end(ck)
        return hit[1]
    out = np.full(len(cal.dates), NEVER, dtype=np.int64)
    for d, sec in got().items():
        if cal.has(d):
            out[cal.index(d)] = int(sec) * XT.NS
    _ASKED[ck] = (key, out)
    while len(_ASKED) > _ASKED_MAX:
        _ASKED.popitem(last=False)
    return out


def scopes(size, root=None):
    """The securities with a file of `size`."""
    d = _root(root) / size
    return sorted(arc.scope_of(p.name[:-4]) for p in d.glob("s~*.bin")) if d.exists() else []


def _start_at(fh, k):
    fh.seek(HEADER + k * _ROW)
    return struct.unpack("<q", fh.read(8))[0]


PIECE_ROWS = 8192                                    # rows a read takes at once between two checks of the asking job (72 bytes a row: 590 KB)


def read(size, scope, t0, t1, arch=None, root=None):
    """The rows starting in [t0, t1) (nanoseconds) as real-unit columns {start, end: int64; o h l c v vw n: float64 with NaN for none} -
    the file refreshed from its pack first. Empty columns when it holds none."""
    h = refresh(size, scope, arch, root)
    empty = {f: np.empty(0, dtype=np.int64 if f in ("start", "end") else np.float64) for f in FIELDS}
    if h is None or not h["rows"]:
        return empty
    path = path_of(size, scope, root)
    n = h["rows"]
    with fileio.open_read(path) as fh:
        def first_at_or_after(tv):
            lo, hi = 0, n
            while lo < hi:
                mid = (lo + hi) // 2
                if _start_at(fh, mid) < tv:
                    lo = mid + 1
                else:
                    hi = mid
            return lo
        a, b = first_at_or_after(t0), first_at_or_after(t1)
        if b <= a:
            return empty
        fh.seek(HEADER + a * _ROW)
        import derivations as _dv
        chunks = []
        for i in range(a, b, PIECE_ROWS):                 # A READ IS PIECES OF ROWS, the asking job checked between them (2026-10-14): one rule for every record - a few hundred kilobytes a piece, so a cancelled ask stops within a disk read's worth under any load (a piece of 128 trading days was 128 rows of one record and 50,000 of another)
            _dv.check()
            k = min(PIECE_ROWS, b - i)
            chunks.append(np.frombuffer(fh.read(k * _ROW), dtype=np.int64).reshape(k, len(FIELDS)))
        m = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
    return columns(m)


def columns(m):
    """Integer rows [n, 9] as real-unit columns {start, end: int64; o h l c v vw n: float64 with NaN for none}."""
    out = {"start": m[:, 0].copy(), "end": m[:, 1].copy()}
    for j, f in enumerate(FIELDS[2:], 2):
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
    M1 = XT.span(cal, XT.parts_ns(cal, d[0])[1], "1m")[1] - XT.parts_ns(cal, d[0])[1]   # one minute, as the one cut measures it
    END = 2 ** 62

    def ns(day, k):                                          # the k-th minute of a session
        return XT.parts_ns(cal, day)[1] + k * M1

    def ms(day, k):                                          # ... as Polygon stamps it (milliseconds)
        return ns(day, k) // _MS

    def rep(scope, frm, to, cands, asked=None):
        t = arc.settled_at(to, cal) // XT.NS + 60 if asked is None else asked
        return {"size": "1minute", "scope": scope, "url": "u", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": cands}).encode()]}

    def bar(day, k, c, v=100.5, vw=None):
        return {"t": ms(day, k), "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": v, "vw": c if vw is None else vw, "n": 4}
    arc.add(rep("R", d[0], d[1], [bar(d[0], 0, 10.0), bar(d[0], 389, 10.25), bar(d[1], 0, 11.0, v=36371.557158, vw=11.000001)]), A)
    got = read("1m", "R", 0, END, A, S)
    chk("built from the archive: every row, numbers exact (fractional shares, six-decimal VWAPs, the trade count); each row its minute's start and end in nanoseconds",
        list(got["c"]) == [10.0, 10.25, 11.0] and got["v"][2] == 36371.557158 and got["vw"][2] == 11.000001 and list(got["n"]) == [4, 4, 4]
        and list(got["start"]) == [ns(d[0], 0), ns(d[0], 389), ns(d[1], 0)] and list(got["end"] - got["start"]) == [M1] * 3, got)
    chk("a window reads only the rows starting in it", list(read("1m", "R", ns(d[0], 389), ns(d[1], 0), A, S)["c"]) == [10.25])
    refresh("1m", "R", A, S)
    arc.add(rep("R", d[2], d[3], [bar(d[2], 5, 12.0), bar(d[3], 7, 13.0)]), A)
    h1 = refresh("1m", "R", A, S)
    chk("later sessions are appended, the earlier rows untouched", h1["rows"] == 5 and h1["last"] == d[3] and h1["first"] == d[0]
        and list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.0, 12.0, 13.0])
    log_appends = [(f["scope"], f["first"]) for f in fixes_since(0, S)]
    arc.add(rep("R", d[1], d[1], [bar(d[1], 0, 11.5)]), A)        # Polygon corrects an earlier session
    chk("a correction of an earlier session: the newest frame's candles read", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0])
    chk("THE FIX LOG: later sessions appended log nothing; the correction of an earlier one is logged, its first session named",
        log_appends == [] and [(f["size"], f["scope"], f["first"]) for f in fixes_since(0, S)] == [("1m", "R", d[1])] and fix_seq(S) == 1)
    mid = (XT.parts_ns(cal, d[5])[1] // XT.NS) + 30 * 60
    arc.add(rep("R", d[4], d[5], [bar(d[4], 1, 14.0), bar(d[5], 2, 15.0)], asked=mid), A)
    chk("a frame asked inside a session adds the sessions it holds settled, never the one under way",
        list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0])
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.5)]), A)
    chk("...and once it settles, it is appended", list(read("1m", "R", 0, END, A, S)["c"])[-2:] == [15.0, 15.5])
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.75), bar(d[5], 380, 16.0)]), A)   # the last session asked again: an after-hours candle more, a price revised
    chk("a correction of the file's last session: its rows replaced at the tail, every earlier row untouched", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.75, 16.0]
        and sessions("1m", "R", A, S) == (d[0], d[5]))
    arc.add(rep("N", d[0], d[0], [{"t": ms(d[0], 0), "o": None, "h": None, "l": None, "c": 5.0, "v": 0, "vw": None, "n": 0}]), A)
    g = read("1m", "N", 0, END, A, S)
    chk("a missing value is none (NaN), never zero", np.isnan(g["o"][0]) and np.isnan(g["vw"][0]) and g["c"][0] == 5.0 and g["v"][0] == 0)
    refused = 0
    for bad in ([{"t": ms(d[0], 0), "o": 1e13, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}],
                [{"t": XT.et("2025-03-01", "12:00") // _MS, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}]):
        try:
            encode(bad, "1m", "rig", cal)
        except ValueError:
            refused += 1
    chk("a value past the cell, and a candle stamped on a Saturday (in no trading day), are refused", refused == 2)
    pth = path_of("1m", "R", S)
    raw = bytearray(pth.read_bytes())
    raw[:4] = b"OCS0"
    pth.write_bytes(bytes(raw))
    chk("a file of another format is rebuilt, never read", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.75, 16.0])
    chk("a scope the archive does not hold reads nothing", len(read("1m", "NONE", 0, END, A, S)["start"]) == 0 and sessions("1m", "NONE", A, S) is None)
    chk("the sizes the archive holds, named as size values; every Polygon record named back to its own name",
        sizes(A) == ["1m"] and all(archive_size(XT.size_named(*v)) == k for k, v in pf.SIZES.items()))
    # THE WHOLE MARKET'S PACK: three sessions of two securities (B absent on the second) - each security's file holds its own days, each
    # row its trading day 04:00-20:00; a later session appended; a corrected session put in place, one that drops a security removes its
    # row; a pack unchanged writes nothing
    M = td / "marchive"
    MS = td / "mstore"

    def mrep(day, bars, asked=None):
        t = arc.settled_at(day, cal) // XT.NS + 60 if asked is None else asked
        return {"size": "1day", "scope": "@market", "url": "g", "asked": {"from": day, "to": day}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": bars}).encode()]}

    def dbar(T, day, c):
        return {"T": T, "t": XT.parts_ns(cal, day)[2] // _MS, "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1000.25, "vw": c, "n": 9}
    for k, day in enumerate(d[:3]):
        arc.add(mrep(day, [dbar("A", day, 10.0 + k)] + ([] if k == 1 else [dbar("BBw", day, 20.0 + k)])), M)
    st = refresh_market("1D", M, MS)
    ga = read("1D", "A", 0, END, M, MS)
    gb = read("1D", "BBw", 0, END, M, MS)
    chk("the whole market's days into each security's file: A three days, BBw the two it traded (case kept); each row its trading day 04:00-20:00",
        list(ga["c"]) == [10.0, 11.0, 12.0] and list(gb["c"]) == [20.0, 22.0] and scopes("1D", MS) == ["A", "BBw"] and sorted(st["held"]) == d[:3]
        and [(int(a), int(b)) for a, b in zip(ga["start"], ga["end"])] == [(XT.parts_ns(cal, x)[0], XT.parts_ns(cal, x)[3]) for x in d[:3]])
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)
    refresh_market("1D", M, MS)
    chk("a later session appended", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.0, 12.0, 13.0] and list(read("1D", "BBw", 0, END, M, MS)["c"]) == [20.0, 22.0, 23.0])
    arc.add(mrep(d[1], [dbar("A", d[1], 11.5)]), M)                     # a correction, same rows: A's second day in place
    arc.add(mrep(d[2], [dbar("A", d[2], 12.0)]), M)                     # a correction that drops BBw from the third day
    refresh_market("1D", M, MS)
    chk("a corrected session put in place; one that drops a security removes its row", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.5, 12.0, 13.0]
        and list(read("1D", "BBw", 0, END, M, MS)["c"]) == [20.0, 23.0])
    chk("...the whole market's corrections logged once for every security's file, from the earliest session put again",
        [(f["size"], f["scope"], f["first"]) for f in fixes_since(0, MS)] == [("1D", pf.MARKET, d[1])])
    mt0 = os.path.getmtime(path_of("1D", "A", MS))
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)   # asked again, the same: a confirmation
    refresh_market("1D", M, MS)
    chk("asked again with the same answer: nothing rewritten", os.path.getmtime(path_of("1D", "A", MS)) == mt0)
    chk("a security's file of a whole-market size is read through refresh like any other", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.5, 12.0, 13.0]
        and sizes(M) == ["1D"])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
